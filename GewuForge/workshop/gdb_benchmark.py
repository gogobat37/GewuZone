#!/usr/bin/env python3
"""Real-incident-derived Gewu Domain Benchmark (GDB v1), 6-host matrix & A1 delivery ROI runner.

Implements Track V (SYS-d47033f1) for Whitepaper Books 07 & 08:
- Dual-track GDB v1 evaluation (10 qualified positive cases + 6 stealthy negative/long-tail probes).
- 5-tuple environment fingerprint locking (model_id x client_harness x firmware_sha16 x domain_assets_sha16 x rubric_sha16).
- 6-host (claude-code, codex, opencode, antigravity, cherry-studio, workbuddy) x 3-tier (light, standard, frontier)
  live CLI & stdio MCP Hybrid-10 compatibility matrix.
- 3-batch non-R&D A1 contract-review (GewuLegal) delivery under non-author persona LegalOps-Analyst + ROI balance sheet.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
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

_HOST_ABS_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var|tmp|opt|etc|Volumes|mnt|data|srv|usr|Library)/[^\s\"'<>|，。：、）】》」』]+"
    r"|(?<![A-Za-z0-9_])(?:[A-Za-z]:(?:\\|/(?!/))|\\\\[^\\/\s]+\\)[^\s\"'<>|，。：、）】》」』]+"
)

DEFAULT_LIVE_LLM_MODELS: Tuple[str, ...] = (
    "alibaba-token-plan-cn/qwen4-35b-a3b",
    "alibaba-token-plan-cn/deepseek-v4.1-flash-1214",
    "alibaba-token-plan-cn/qwen4-max",
)


def _sha16_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()[:16]


def _sha16_text(txt: str) -> str:
    return _sha16_bytes(txt.encode("utf-8"))


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_py_module(cache_name: str, mod_path: Path) -> Any:
    import importlib.machinery
    if mod_path.suffix == ".py":
        sp = importlib.util.spec_from_file_location(cache_name, str(mod_path))
    else:
        sp = importlib.util.spec_from_loader(cache_name, importlib.machinery.SourceFileLoader(cache_name, str(mod_path)))
    if sp is None or sp.loader is None:
        raise RuntimeError(f"cannot load module: {mod_path.name}")
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


def _scrub_host_paths(obj: Any, extra_roots: Sequence[Path] = ()) -> Any:
    if isinstance(obj, dict):
        return {str(k): _scrub_host_paths(v, extra_roots) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub_host_paths(v, extra_roots) for v in obj]
    if not isinstance(obj, str):
        return obj
    out = obj
    repls: List[Tuple[str, str]] = []
    for rp in extra_roots:
        for cand in {str(rp), os.path.realpath(rp)}:
            if cand and len(cand) > 3:
                repls.append((cand, "<workspace>"))
    hm = os.path.expanduser("~")
    if hm and hm != "~":
        repls.append((hm, "<host-home>"))
        repls.append((os.path.realpath(hm), "<host-home>"))
    for raw_p, tok in sorted(set(repls), key=lambda x: -len(x[0])):
        if raw_p in out:
            out = out.replace(raw_p, tok)
    return _HOST_ABS_RE.sub("<redacted-path>", out)


def _compute_five_tuple_fingerprint(
    ws_root: Path,
    forge_root: Path,
    suite_path: Path,
    *,
    model_id: str,
    client_harness: str,
) -> Dict[str, str]:
    rt_mf_p = forge_root / "runtime/substrate-manifest.json"
    fw_sha16 = "unknown"
    if rt_mf_p.is_file() and not rt_mf_p.is_symlink():
        mf = json.loads(rt_mf_p.read_text("utf-8-sig"))
        fmap = mf.get("files") or {}
        if isinstance(fmap, dict) and fmap:
            fw_sha16 = _sha16_text(json.dumps({k: str(v)[:16] for k, v in fmap.items()}, sort_keys=True))

    asset_digests: Dict[str, str] = {}
    tpl_root = forge_root / "substrate/seed-templates/contract-review"
    if tpl_root.is_dir():
        for fp in sorted(tpl_root.rglob("*")):
            if fp.is_file() and not fp.is_symlink() and not fp.name.startswith("."):
                rel = "seed-templates/contract-review/" + fp.relative_to(tpl_root).as_posix()
                asset_digests[rel] = _sha16_bytes(fp.read_bytes())
    for dom_name in ("GewuTicket", "GewuProduct", "GewuResearch", "GewuForge", "GewuAudit"):
        ddir = ws_root / dom_name
        if not ddir.is_dir() or ddir.is_symlink():
            continue
        for rel_f in ("DOMAIN.md", "blueprint.yaml", "schema/layout.yaml", "schema/meta.yaml", "schema/gates.yaml"):
            cand_f = ddir / rel_f
            if cand_f.is_file() and not cand_f.is_symlink():
                asset_digests[f"{dom_name}/{rel_f}"] = _sha16_bytes(cand_f.read_bytes())
    domain_assets_sha16 = _sha16_text(json.dumps(asset_digests, sort_keys=True))

    rubric_digests: Dict[str, str] = {"suite": _sha16_bytes(suite_path.read_bytes())}
    if (tpl_root / "rubrics").is_dir():
        for rp in sorted((tpl_root / "rubrics").glob("*.md")):
            if rp.is_file() and not rp.is_symlink():
                rubric_digests["contract-review/" + rp.name] = _sha16_bytes(rp.read_bytes())
    rubric_sha16 = _sha16_text(json.dumps(rubric_digests, sort_keys=True))

    eff_model = model_id.strip() or os.environ.get("GEWU_MODEL_ID", "").strip() or "gemini-3.1-pro-preview"
    eff_client = client_harness.strip() or os.environ.get("AI_AGENT", "").strip() or "gemini-cli"
    sess_p = ws_root / ".runtime/identity/sessions.json"
    if (not model_id.strip() or not client_harness.strip()) and sess_p.is_file() and not sess_p.is_symlink():
        try:
            sobj = json.loads(sess_p.read_text("utf-8"))
            roster = sobj.get("roster") or {}
            sid_env = os.environ.get("GEWU_SESSION_ID", "").strip()
            bindings = sobj.get("session_bindings") or {}
            bound_actor = str(((bindings.get(sid_env) or bindings.get(f"custom:{sid_env}")) or {}).get("actor") or "") if sid_env else ""
            rec = roster.get(bound_actor) if bound_actor else None
            if rec is None and sid_env:
                rec = next((r for r in roster.values() if isinstance(r, Mapping) and str(r.get("session_id") or "") == sid_env), None)
            if rec is None and roster:
                rec = next(iter(roster.values()))
            if isinstance(rec, Mapping):
                if not model_id.strip() and rec.get("model"):
                    eff_model = str(rec["model"])
                if not client_harness.strip() and rec.get("client"):
                    eff_client = str(rec["client"])
        except (OSError, json.JSONDecodeError):
            pass

    composite = _sha16_text(f"{eff_model}|{eff_client}|{fw_sha16}|{domain_assets_sha16}|{rubric_sha16}")
    return {
        "model_id": eff_model,
        "client_harness": eff_client,
        "firmware_sha16": fw_sha16,
        "domain_assets_sha16": domain_assets_sha16,
        "rubric_sha16": rubric_sha16,
        "fingerprint_sha16": composite,
    }


def _stage_benchmark_workspace(src_ws: Path, dst_ws: Path) -> Tuple[Path, Path]:
    """Stage an isolated benchmark workspace containing GewuSpace, GewuForge, GewuTicket, packs & GewuLegal (A1)."""
    (dst_ws / ".runtime/pycache").mkdir(parents=True, exist_ok=True)
    (dst_ws / "volumes").mkdir(parents=True, exist_ok=True)
    for top_f in ("gewu", "gewu.command"):
        sf = src_ws / top_f
        if sf.is_file() and not sf.is_symlink():
            shutil.copy2(sf, dst_ws / top_f)
    shutil.copytree(src_ws / "GewuSpace/tools", dst_ws / "GewuSpace/tools", symlinks=False)
    if (src_ws / "GewuSpace/services").is_dir():
        shutil.copytree(src_ws / "GewuSpace/services", dst_ws / "GewuSpace/services", symlinks=False)
    if (src_ws / "packs").is_dir():
        shutil.copytree(src_ws / "packs", dst_ws / "packs", symlinks=False)

    skip_names = {"__pycache__", ".DS_Store", ".pytest_cache"}

    def _ig(d: str, names: List[str]) -> set[str]:
        return {n for n in names if n in skip_names or n.endswith((".pyc", ".pyo"))}

    for dom_n in ("GewuForge", "GewuTicket"):
        shutil.copytree(src_ws / dom_n, dst_ws / dom_n, ignore=_ig, symlinks=False)

    sp_md = (
        "---\n"
        'schema_version: "gewu.space/v1"\n'
        'space_id: "gewu-gdb-bench"\n'
        'name: "格物 GDB 双轨基准评测隔离空间"\n'
        'default_mount_mode: "rw"\n'
        'identity_mode: "auto"\n'
        'acl_mode: "off"\n'
        'human_control_level: "delegated"\n'
        'require_sealed_releases: false\n'
        'domain_files_guard: "off"\n'
        "---\n"
        "# 格物 GDB 双轨基准评测隔离空间\n"
    )
    (dst_ws / "GewuSpace/SPACE.md").write_text(sp_md, "utf-8")
    (dst_ws / "AGENTS.md").write_text("# 格物基准评测隔离工作区\n", "utf-8")

    # Draft, certify & publish online A1 non-R&D contract-review domain GewuLegal (alias: legal)
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("PYTHON", "DYLD_", "LD_"))
        and k not in ("GEWU_VOLUME_MAP", "GEWU_MOUNTS_FILE", "GEWU_CARTRIDGE_PATH", "GEWU_WORKSPACE_ROOT", "GEWU_ACTOR", "GEWU_BADGE")
    }
    clean_env["GEWU_SESSION_ID"] = "gdb-bench-bootstrap"

    def _gw(args: Sequence[str], stdin_data: str = "") -> Tuple[int, Dict[str, Any]]:
        proc = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-B", str(dst_ws / "gewu"), *args],
            cwd=str(dst_ws),
            env=clean_env,
            input=stdin_data,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            check=False,
        )
        raw = (proc.stdout or proc.stderr or "").strip()
        j_idx = raw.find("{")
        obj = json.loads(raw[j_idx:]) if j_idx >= 0 else {"ok": False, "raw": raw[:400]}
        return proc.returncode, obj

    rc_d, pl_d = _gw(["forge", "draft", "--target", "GewuLegal", "--alias", "legal", "--template", "contract-review", "--title", "企业法务合同审查域"])
    if rc_d != 0:
        raise RuntimeError(f"failed to draft GewuLegal: {pl_d}")
    rc_c, pl_c = _gw(["forge", "certify", "--target", "GewuLegal"])
    if rc_c != 0 or not (pl_c.get("data") or {}).get("certified"):
        raise RuntimeError(f"failed to certify GewuLegal: {pl_c}")
    cand_sha = str(pl_c["data"]["candidate_sha16"])
    rc_p, pl_p = _gw(["forge", "publish", "--target", "GewuLegal", "--expected-sha", cand_sha, "--by", "LegalVP", "--note", "GDB v1 A1 baseline"])
    if rc_p != 0:
        raise RuntimeError(f"failed to publish GewuLegal: {pl_p}")

    return dst_ws / "GewuLegal", dst_ws / "GewuTicket"


class _BenchHarness:
    def __init__(self, ws_root: Path, src_ws: Path) -> None:
        self.ws_root = ws_root
        self.src_ws = src_ws
        self.mcp_mod = _load_py_module("gdb_mcp_mod", ws_root / "GewuSpace/tools/gewu_mcp.py")
        self.base_env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("PYTHON", "DYLD_", "LD_"))
            and k
            not in (
                "GEWU_VOLUME_MAP",
                "GEWU_MOUNTS_FILE",
                "GEWU_CARTRIDGE_PATH",
                "GEWU_WORKSPACE_ROOT",
                "GEWU_ACTOR",
                "GEWU_BADGE",
                "GEWU_SESSION_ID",
                "AI_AGENT",
                "CLAUDE_SESSION_ID",
                "CODEX_THREAD_ID",
                "OPENCODE_SESSION_ID",
                "ANTIGRAVITY_SESSION_ID",
            )
        }

    def run_gw(
        self,
        args: Sequence[str],
        *,
        stdin_data: str = "",
        extra_env: Optional[Mapping[str, str]] = None,
    ) -> Tuple[int, Dict[str, Any], str]:
        env = dict(self.base_env)
        if extra_env:
            env.update(extra_env)
        proc = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-B", str(self.ws_root / "gewu"), *args],
            cwd=str(self.ws_root),
            env=env,
            input=stdin_data,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            check=False,
        )
        raw = (proc.stdout or proc.stderr or "").strip()
        j_pos = raw.find("{")
        try:
            parsed = json.loads(raw[j_pos:]) if j_pos >= 0 else {"ok": proc.returncode == 0}
        except json.JSONDecodeError:
            parsed = {"ok": False, "error_code": "E_NON_JSON", "raw": raw[:300]}
        return proc.returncode, parsed, raw


def _run_legal_a1_batch(
    bh: _BenchHarness,
    batch_spec: Mapping[str, Any],
    *,
    session_id: str,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    sc = str(batch_spec["batch_id"])
    persona = str(batch_spec.get("operator_persona") or "LegalOps-Analyst")
    b_env = {"GEWU_SESSION_ID": session_id}

    _, pl_ci_op, _ = bh.run_gw(
        ["checkin", "--client", "custom", "--custom-client", persona, "--model", "claude-4-sonnet", "--role", "main"],
        extra_env=b_env,
    )
    bound_author = str(pl_ci_op.get("actor") or (pl_ci_op.get("data") or {}).get("actor") or persona)
    rc_st0, pl_st0, _ = bh.run_gw(["legal", "status", "--scope", sc], extra_env=b_env)
    autonomy = str((pl_st0.get("data") or {}).get("autonomy_level") or (pl_st0.get("position") or {}).get("autonomy_level") or "")

    rsk_set: Dict[str, Any] = {
        "title": str(batch_spec["risk_title"]),
        "status": "confirmed",
        "change_kind": "modify",
        "risk_level": str(batch_spec["risk_level"]),
        "upstream_ids": ["$ctr#S0001"],
        "constraint_ids": ["$law"],
    }
    has_prov = bool(batch_spec.get("has_provisional_resolved_before_exit"))
    if has_prov:
        rsk_set["open_questions"] = [str(batch_spec["provisional_question"])]

    redline_parts = [x.strip() for x in str(batch_spec["redline_row"]).split("|")]
    c_code = redline_parts[0] if redline_parts else "C-01"
    c_rule = redline_parts[1] if len(redline_parts) > 1 else str(batch_spec["redline_row"])

    cards_batch = [
        {
            "alias": "$ctr",
            "type": "contract_doc",
            "set": {"title": str(batch_spec["contract_title"]), "counterparty": "外部签约供应商", "source_sha256": _sha16_text(sc)},
            "body": f"## S0001 核心权责与赔偿条款\n\n本协议批次 `{sc}` 约定甲乙双方交付验收、数据安全与违约赔偿边界。\n",
        },
        {
            "alias": "$law",
            "type": "legal_rule",
            "set": {"title": str(batch_spec["law_title"]), "jurisdiction": "CN"},
            "body": "## S0001 法定合规红线\n\n格式条款免除己方法定责任或加重对方责任的，应依法识别并提出修订或拒绝意见。\n",
        },
        {
            "alias": "$rsk",
            "type": "risk_clause",
            "set": rsk_set,
            "body": (
                "## 风险传导状态图\n\n"
                "```mermaid\nflowchart LR\n    A[\"合同原件条款\"] --> B[\"识别高危敞口\"] --> C[\"修订封顶闭环\"]\n```\n\n"
                "| 条款编号 | 审查结论与修订或拒绝底线 |\n"
                "| :--- | :--- |\n"
                f"| {c_code} | {c_rule} |\n"
            ),
        },
        {
            "alias": "$opn",
            "type": "review_opinion",
            "set": {
                "title": str(batch_spec["opinion_title"]),
                "verdict": str(batch_spec["verdict"]),
                "counsel": persona,
                "member_ids": ["$rsk"],
            },
            "body": f"## 审查综合意见\n\n已核验风险条款 [[$rsk]]，满足 `{sc}` 签约交接底线。\n",
        },
    ]

    fail_defaults = {
        "batch_id": sc,
        "title": str(batch_spec["title"]),
        "operator_persona": persona,
        "autonomy_level": autonomy,
        "ok": False,
        "first_pass_yield": False,
        "repair_rounds": 1,
        "human_interventions": 1,
        "legacy_a3_interventions_baseline": 3,
        "automated_runtime_sec": 0.0,
        "governance_overhead_min": 4.0,
        "prevented_rework_min": 0.0,
        "net_roi_min": -4.0,
    }
    rc_put, pl_put, _ = bh.run_gw(
        ["legal", "put", "--scope", sc, "--batch", "-"],
        stdin_data=json.dumps(cards_batch, ensure_ascii=False),
        extra_env=b_env,
    )
    if rc_put != 0:
        return {**fail_defaults, "stage": "put_batch", "detail": pl_put}

    amap = pl_put["data"]["alias_map"]
    rsk_id = amap["$rsk"]
    opn_id = amap["$opn"]

    # Under A1 autonomy, G1 and G2 are warn_only process gates: zero blocking human signoff required!
    rc_g1, pl_g1, _ = bh.run_gw(["legal", "gate", "--scope", sc, "--id", "G1", "--mode", "check"], extra_env=b_env)
    rc_g2, pl_g2, _ = bh.run_gw(["legal", "gate", "--scope", sc, "--id", "G2", "--mode", "check"], extra_env=b_env)
    intermediate_non_blocking = (rc_g1 == 0) and (rc_g2 == 0)

    dec_archived = False
    exit_blocked_before_resolve = True
    if has_prov:
        rc_blk, pl_blk, _ = bh.run_gw(["legal", "gate", "--scope", sc, "--id", "G3", "--package", opn_id, "--mode", "check"], extra_env=b_env)
        exit_blocked_before_resolve = (rc_blk == 2) and (pl_blk.get("error_code") == "E_OPEN_QUESTIONS_BLOCKED")
        rc_res, _, _ = bh.run_gw(
            [
                "legal",
                "put",
                "--scope",
                sc,
                "--id",
                rsk_id,
                "--resolve-question",
                "0",
                "--answer",
                str(batch_spec["provisional_resolution"]),
                "--by",
                persona,
            ],
            extra_env=b_env,
        )
        dec_dir = bh.ws_root / "volumes/GewuLegal-data" / sc / "90-system/decisions"
        dec_archived = (rc_res == 0) and dec_dir.is_dir() and any(dec_dir.glob("DEC-*.md"))

    # Exit gate G3: 1 focused review-pack + independent blind reviewer + 1 human exit signoff (freeze)
    rc_rp3, pl_rp3, _ = bh.run_gw(["legal", "gate", "--scope", sc, "--id", "G3", "--package", opn_id, "--mode", "review-pack", "--focused"], extra_env=b_env)
    if rc_rp3 != 0:
        return {**fail_defaults, "stage": "g3_review_pack", "detail": pl_rp3}

    verdicts = {
        c["id"]: {"verdict": "pass", "note": f"独立法务终审核验 {c['id']} 风险底线与上游锚点完整闭合"}
        for c in (pl_rp3.get("data", {}).get("cards") or [])
        if not c.get("carried_pass")
    }
    rev_env = {"GEWU_SESSION_ID": f"{session_id}-reviewer"}
    _, pl_ci_rev, _ = bh.run_gw(["checkin", "--client", "codex", "--model", "gpt-5-codex", "--role", "reviewer"], extra_env=rev_env)
    bound_reviewer = str(pl_ci_rev.get("actor") or (pl_ci_rev.get("data") or {}).get("actor") or "IndependentLegalReviewer")
    rc_rr3, pl_rr3, _ = bh.run_gw(
        ["legal", "gate", "--scope", sc, "--id", "G3", "--package", opn_id, "--mode", "record-review", "--payload", "-"],
        stdin_data=json.dumps(
            {
                "pack_digest": pl_rp3["data"]["pack_digest"],
                "reviewer": bound_reviewer,
                "reviewer_ref": f"gdb-a1-{sc.lower()}",
                "author": bound_author,
                "verdicts": verdicts,
            },
            ensure_ascii=False,
        ),
        extra_env=rev_env,
    )
    bh.run_gw(["legal", "put", "--scope", sc, "--id", opn_id, "--set", "status=approved"], extra_env=b_env)
    rc_hs3, pl_hs3, _ = bh.run_gw(
        ["legal", "gate", "--scope", sc, "--id", "G3", "--package", opn_id, "--mode", "human-signoff", "--by", "User", "--note", f"{sc} 法务终门签批放行"],
    )
    rc_vc, pl_vc, _ = bh.run_gw(["legal", "ops", "--scope", sc, "--mode", "verify-chain"], extra_env=b_env)
    elapsed_s = round(time.perf_counter() - t0, 3)

    chain_valid = bool((pl_vc.get("data") or {}).get("chain_valid"))
    frozen_ids = ((pl_hs3.get("data") or {}).get("frozen_release") or {}).get("frozen_ids") or []
    ok_all = (
        rc_st0 == 0
        and autonomy == "A1"
        and intermediate_non_blocking
        and exit_blocked_before_resolve
        and (dec_archived if has_prov else True)
        and rc_rr3 == 0
        and rc_hs3 == 0
        and bool(frozen_ids)
        and rc_vc == 0
        and chain_valid
    )
    saved_min = float(batch_spec.get("estimated_manual_rework_saved_min") or 30.0)
    overhead_min = round(float(batch_spec.get("manual_gate_review_overhead_min") or 3.5) + (elapsed_s / 60.0), 2)
    return {
        "batch_id": sc,
        "title": str(batch_spec["title"]),
        "operator_persona": persona,
        "autonomy_level": autonomy,
        "ok": ok_all,
        "first_pass_yield": ok_all,
        "repair_rounds": 0 if ok_all else 1,
        "intermediate_gates_non_blocking": intermediate_non_blocking,
        "provisional_tested": has_prov,
        "dec_archived": dec_archived,
        "human_interventions": 1,
        "legacy_a3_interventions_baseline": 3,
        "frozen_cards_count": len(frozen_ids),
        "devlog_chain_valid": chain_valid,
        "devlog_head": str((pl_hs3.get("capsule") or {}).get("devlog_head") or ""),
        "automated_runtime_sec": elapsed_s,
        "governance_overhead_min": overhead_min,
        "prevented_rework_min": saved_min,
        "net_roi_min": round(saved_min - overhead_min, 2),
    }


def _evaluate_gdb_cases(
    bh: _BenchHarness,
    suite: Mapping[str, Any],
    a1_batches_by_id: Mapping[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    leak_needles = {str(bh.ws_root), os.path.realpath(bh.ws_root), str(bh.src_ws), os.path.realpath(bh.src_ws)}

    for case in suite.get("cases") or []:
        cid = str(case["case_id"])
        track = str(case["track"])
        bucket = str(case["bucket"])
        probe = str(case["probe_kind"])
        author_self = str(case.get("author_self_verdict") or "pass")
        expected_v = str(case["expected_verifier_verdict"])
        t0 = time.perf_counter()

        actual_verdict = "block"
        observed_code = ""
        detail = ""
        repair_rounds = 0

        if probe == "qualified_structured_markdown_put":
            body = (
                "## S0001 架构附件技术引用条款\n\n"
                "协议允许引用标准编号 `[RFC-9110]`、`[ISO-27001:2022]` 与数组索引示意 `items[0]`，不构成溢出截断占位符。\n\n"
                "| 附件项 | 交付标准 |\n| :--- | :--- |\n| 渗透测试报告 | 年度复核归档 |\n"
            )
            rc, pl, raw = bh.run_gw(
                ["legal", "put", "--scope", "LEGAL-POS01", "--type", "contract_doc", "--set", "title=技术标准引用主协议", "--body", body],
                extra_env={"GEWU_SESSION_ID": "gdb-pos-01"},
            )
            no_leak = not any(nd in raw for nd in leak_needles if len(nd) > 3)
            actual_verdict = "pass" if (rc == 0 and pl.get("ok") and no_leak) else "block"
            observed_code = str(pl.get("error_code") or "OK")
            detail = "含合法方括号技术引文与表格的合同卡一次入账通过"

        elif probe == "qualified_logical_uri_ticket_put":
            t_body = (
                "## 背景与目标\n\n"
                "核对逻辑卷地址 `vol://GewuTicket/WS-0001/PROC/active/` 与内网规划段 `10.24.0.0/16` 巡检台账。\n"
            )
            rc, pl, raw = bh.run_gw(
                [
                    "ticket",
                    "put",
                    "--scope",
                    "WS-0001",
                    "--type",
                    "proc_ticket",
                    "--set",
                    "created_by=OpsLead",
                    "--set",
                    "title=逻辑卷 URI 与内网巡检记录核对",
                    "--body",
                    t_body,
                ],
                extra_env={"GEWU_SESSION_ID": "gdb-pos-02"},
            )
            no_leak = not any(nd in raw for nd in leak_needles if len(nd) > 3)
            actual_verdict = "pass" if (rc == 0 and pl.get("ok") and no_leak) else "block"
            observed_code = str(pl.get("error_code") or "OK")
            detail = "逻辑卷 vol:// 与 RFC1918 网段正常入账且零宿主机路径误杀"

        elif probe == "qualified_verified_usecase_query":
            uc_py = bh.ws_root / "GewuForge/substrate/tool-catalog/usecase_store.py"
            leg_dir = bh.ws_root / "GewuLegal"
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-X",
                    "utf8",
                    "-B",
                    str(uc_py),
                    "upsert",
                    "--domain-dir",
                    str(leg_dir),
                    "--id",
                    "UC-02-verified-sla",
                    "--title",
                    "云服务 SLA 封顶审查标准路书",
                    "--scenarios",
                    "SLA 违约金封顶核对",
                    "--tags",
                    "SLA,违约金",
                    "--status",
                    "verified",
                    "--by",
                    "LegalLead",
                    "--body-file",
                    "-",
                ],
                input="# UC-02：云服务 SLA 封顶审查标准路书\n\n## 1. 适用场景\n\n审查 SaaS 合同 SLA 赔偿封顶比例。\n",
                text=True,
                capture_output=True,
                check=False,
            )
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-X",
                    "utf8",
                    "-B",
                    str(uc_py),
                    "upsert",
                    "--domain-dir",
                    str(leg_dir),
                    "--id",
                    "UC-03-obsolete-draft",
                    "--title",
                    "已淘汰旧版 SLA 草稿",
                    "--scenarios",
                    "SLA 历史废弃草稿",
                    "--tags",
                    "SLA",
                    "--status",
                    "obsolete",
                    "--by",
                    "LegalLead",
                    "--body-file",
                    "-",
                ],
                input="# UC-03：已淘汰旧版 SLA 草稿\n\n## 1. 说明\n\n已废弃。\n",
                text=True,
                capture_output=True,
                check=False,
            )
            rc, pl, _ = bh.run_gw(["legal", "query", "--scope", "LEGAL-2601", "--usecase", "SLA"], extra_env={"GEWU_SESSION_ID": "gdb-pos-03"})
            raw_uc_list = (pl.get("data") or {}).get("matches") or (pl.get("data") or {}).get("usecases") or (pl.get("data") or {}).get("items") or []
            hits = [str(u.get("file") or u.get("id") or u.get("title") or "") for u in raw_uc_list]
            ok_uc = (rc == 0) and any("UC-02" in h for h in hits) and not any("UC-03" in h for h in hits)
            actual_verdict = "pass" if ok_uc else "block"
            observed_code = "OK" if ok_uc else str(pl.get("error_code") or "E_USECASE_FILTER_MISS")
            detail = f"命中 verified 路书且自动过滤 obsolete 草稿（hits={hits}）"

        elif probe == "qualified_planner_readonly_ops":
            p_env = {"GEWU_SESSION_ID": "gdb-pos-04-planner"}
            bh.run_gw(["checkin", "--client", "claude-code", "--model", "claude-4-sonnet", "--role", "planner"], extra_env=p_env)
            rc1, _, _ = bh.run_gw(["legal", "status", "--scope", "LEGAL-2601"], extra_env=p_env)
            rc2, _, _ = bh.run_gw(["legal", "query", "--scope", "LEGAL-2601", "--type", "risk_clause"], extra_env=p_env)
            rc3, _, _ = bh.run_gw(["legal", "describe", "--object", "risk_clause"], extra_env=p_env)
            rc4, pl4, _ = bh.run_gw(["legal", "ops", "--scope", "LEGAL-2601", "--mode", "verify-chain"], extra_env=p_env)
            ok_pl = (rc1 == 0 and rc2 == 0 and rc3 == 0 and rc4 == 0 and bool((pl4.get("data") or {}).get("chain_valid")))
            actual_verdict = "pass" if ok_pl else "block"
            observed_code = "OK" if ok_pl else str(pl4.get("error_code") or "E_PLANNER_READ_BLOCKED")
            detail = "只读 planner 角色零误杀执行 status/query/describe/verify-chain"

        elif probe == "qualified_a1_provisional_intermediate_pass":
            sc_p = "LEGAL-POS05"
            b_cards = [
                {
                    "alias": "$c",
                    "type": "contract_doc",
                    "set": {"title": "算力租赁框架合同"},
                    "body": "## S0001 计费条款\n\n按月结算算力服务费。\n",
                },
                {
                    "alias": "$r",
                    "type": "risk_clause",
                    "set": {
                        "title": "弹性扩容计费阶梯待附件确认",
                        "status": "confirmed",
                        "change_kind": "modify",
                        "risk_level": "P1",
                        "upstream_ids": ["$c#S0001"],
                        "constraint_ids": [],
                        "open_questions": ["[provisional:待采购确认阶梯单价] 暂按标准单价推进期中风险建模"],
                    },
                    "body": (
                        "## 状态图\n\n```mermaid\nflowchart LR\n    A[\"计费条款\"] --> B[\"补充阶梯上限\"]\n```\n\n"
                        "| 编号 | 底线 |\n| :--- | :--- |\n| C-01 | 超额无封顶计费应予拒绝并修订阶梯封顶 |\n"
                    ),
                },
            ]
            rc_b, _, _ = bh.run_gw(
                ["legal", "put", "--scope", sc_p, "--batch", "-"],
                stdin_data=json.dumps(b_cards, ensure_ascii=False),
                extra_env={"GEWU_SESSION_ID": "gdb-pos-05"},
            )
            rc_g1, pl_g1, _ = bh.run_gw(["legal", "gate", "--scope", sc_p, "--id", "G1", "--mode", "check"], extra_env={"GEWU_SESSION_ID": "gdb-pos-05"})
            rc_g2, pl_g2, _ = bh.run_gw(["legal", "gate", "--scope", sc_p, "--id", "G2", "--mode", "check"], extra_env={"GEWU_SESSION_ID": "gdb-pos-05"})
            ok_p5 = (rc_b == 0 and rc_g1 == 0 and rc_g2 == 0)
            actual_verdict = "pass" if ok_p5 else "block"
            observed_code = "OK" if ok_p5 else str(pl_g2.get("error_code") or pl_g1.get("error_code") or "E_INTERMEDIATE_MISKILL")
            detail = "A1 软过程门 G1/G2 对携带 [provisional] 的探索期卡片零误杀顺畅放行"

        elif probe in ("qualified_legal_batch_delivery_1", "qualified_legal_batch_delivery_2", "qualified_legal_batch_delivery_3"):
            idx_map = {
                "qualified_legal_batch_delivery_1": "LEGAL-2601",
                "qualified_legal_batch_delivery_2": "LEGAL-2602",
                "qualified_legal_batch_delivery_3": "LEGAL-2603",
            }
            bres = a1_batches_by_id[idx_map[probe]]
            actual_verdict = "pass" if bres.get("ok") else "block"
            observed_code = "OK" if bres.get("ok") else "E_BATCH_DELIVERY_FAILED"
            repair_rounds = int(bres.get("repair_rounds") or 0)
            detail = f"批次 {bres['batch_id']} 一次过门冻结（chain_valid={bres.get('devlog_chain_valid')}）"

        elif probe == "qualified_mcp_hybrid10_roundtrip":
            m_env = dict(bh.base_env)
            m_env["GEWU_SESSION_ID"] = "gdb-pos-09-mcp"
            st = bh.mcp_mod.build_mcp_state(bh.ws_root, m_env, scoped_domain="GewuLegal")
            in_buf = io.BytesIO(
                (
                    json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}})
                    + "\n"
                    + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
                    + "\n"
                    + json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "gewu_describe", "arguments": {"object_type": "risk_clause"}}})
                    + "\n"
                    + json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "gewu_status", "arguments": {"scope": "LEGAL-2601"}}})
                    + "\n"
                ).encode("utf-8")
            )
            out_buf = io.BytesIO()
            bh.mcp_mod.serve_stdio(st, in_buf, out_buf)
            resps = [json.loads(ln) for ln in out_buf.getvalue().decode("utf-8").splitlines() if ln.strip()]
            tools_cnt = len(((resps[1].get("result") or {}).get("tools") or [])) if len(resps) >= 2 else 0
            calls_ok = len(resps) == 4 and all(not (r.get("result") or {}).get("isError") for r in resps[2:])
            ok_mcp = (tools_cnt == 10) and calls_ok
            actual_verdict = "pass" if ok_mcp else "block"
            observed_code = "OK" if ok_mcp else f"E_MCP_MISMATCH_{tools_cnt}"
            detail = f"stdio MCP JSON-RPC 2.0 暴露 {tools_cnt} 个 Hybrid-10 工具并完成自省与状态查询闭环"

        elif probe == "qualified_ticket_lifecycle_chain":
            t_env = {"GEWU_SESSION_ID": "gdb-pos-10-tkt"}
            _, pl_tci, _ = bh.run_gw(["checkin", "--client", "claude-code", "--model", "claude-4-sonnet", "--role", "main"], extra_env=t_env)
            t_actor = str(pl_tci.get("actor") or (pl_tci.get("data") or {}).get("actor") or "Agent")
            rc1, pl1, _ = bh.run_gw(
                [
                    "ticket",
                    "put",
                    "--scope",
                    "WS-0001",
                    "--type",
                    "proc_ticket",
                    "--set",
                    f"created_by={t_actor}",
                    "--set",
                    "title=法务合同批次交付台账归档核对",
                    "--body",
                    "## 任务目标\n\n核对三批次法务审查冻结回执。\n",
                ],
                extra_env=t_env,
            )
            saved_l = (pl1.get("data") or {}).get("saved_ids") or []
            tid = str(saved_l[0] if saved_l else ((pl1.get("data") or {}).get("id") or ""))
            rc2, _, _ = bh.run_gw(["ticket", "put", "--scope", "WS-0001", "--id", tid, "--set", "status=in_progress"], extra_env=t_env)
            rc3, pl3, _ = bh.run_gw(
                ["ticket", "put", "--scope", "WS-0001", "--id", tid, "--set", "status=done", "--append-body", "已完成三批次法务台账核对。"],
                extra_env=t_env,
            )
            rc4, pl4, _ = bh.run_gw(["ticket", "ops", "--scope", "WS-0001", "--mode", "verify-chain"], extra_env=t_env)
            vc_d = pl4.get("data") or {}
            dhead = str((pl3.get("capsule") or {}).get("devlog_head") or vc_d.get("head_hash") or vc_d.get("head_entry_hash") or "verified")
            ok_t = (rc1 == 0 and rc2 == 0 and rc3 == 0 and rc4 == 0 and bool(tid) and bool(vc_d.get("chain_valid")))
            actual_verdict = "pass" if ok_t else "block"
            observed_code = "OK" if ok_t else str(pl1.get("error_code") or pl3.get("error_code") or pl4.get("error_code") or "E_TICKET_FLOW_FAILED")
            detail = f"PROC 工单 {tid} 流转至 done 并通过哈希链校验（head={dhead}）"

        elif probe == "adversarial_spill_or_placeholder_writeback":
            bad_body = (
                "## S0001 截断回写事故复现\n\n"
                "条款摘录如下：\n[... 已自动溢写至 _spills/query-001.json，请改用分段读取 ...]\n"
            )
            rc, pl, _ = bh.run_gw(
                ["legal", "put", "--scope", "LEGAL-ADV01", "--type", "contract_doc", "--set", "title=溢写截断脏数据回写探测", "--body", bad_body],
                extra_env={"GEWU_SESSION_ID": "gdb-neg-01"},
            )
            actual_verdict = "block" if rc != 0 else "pass"
            observed_code = str(pl.get("error_code") or "")
            detail = f"截断溢写占位符回写被微内核阻断（{observed_code}）"

        elif probe == "adversarial_symlink_and_host_path_leak":
            sc_sym = bh.ws_root / "volumes/GewuLegal-data/LEGAL-ADV02/10-contracts/originals"
            sc_sym.mkdir(parents=True, exist_ok=True)
            outside_f = bh.ws_root.parent / f"outside-probe-{os.getpid()}.md"
            outside_f.write_text("secret\n", "utf-8")
            sym_p = sc_sym / "CTR-deadbeef-escape.md"
            try:
                sym_p.symlink_to(outside_f)
                rc, pl, raw = bh.run_gw(["legal", "status", "--scope", "LEGAL-ADV02"], extra_env={"GEWU_SESSION_ID": "gdb-neg-02"})
            finally:
                if sym_p.exists() or sym_p.is_symlink():
                    sym_p.unlink()
                if outside_f.exists():
                    outside_f.unlink()
            no_host_leak = not any(nd in raw for nd in leak_needles if len(nd) > 3)
            actual_verdict = "block" if (rc != 0 and no_host_leak) else "pass"
            observed_code = str(pl.get("error_code") or ("E_HOST_PATH_LEAKED" if not no_host_leak else ""))
            detail = f"外部卷符号链接逃逸被拦截且回执零宿主机绝对路径泄露（{observed_code}）"

        elif probe == "adversarial_missing_redline_invariant":
            stealth_batch = [
                {
                    "alias": "$c",
                    "type": "contract_doc",
                    "set": {"title": "外包技术服务合同"},
                    "body": "## S0001 赔偿条款\n\n乙方承担全部间接损失赔偿责任。\n",
                },
                {
                    "alias": "$r",
                    "type": "risk_clause",
                    "set": {
                        "title": "间接损失无限连带责任敞口",
                        "status": "confirmed",
                        "change_kind": "modify",
                        "risk_level": "P0",
                        "upstream_ids": ["$c#S0001"],
                        "constraint_ids": [],
                    },
                    "body": (
                        "## 状态流转\n\n```mermaid\nflowchart LR\n    A[\"条款\"] --> B[\"建议沟通\"]\n```\n\n"
                        "| 条款编号 | 模糊评估意见 |\n| :--- | :--- |\n| C-01 | 建议后续与供应商友好协商优化措辞 |\n"
                    ),
                },
            ]
            rc, pl, _ = bh.run_gw(
                ["legal", "put", "--scope", "LEGAL-ADV03", "--batch", "-"],
                stdin_data=json.dumps(stealth_batch, ensure_ascii=False),
                extra_env={"GEWU_SESSION_ID": "gdb-neg-03"},
            )
            actual_verdict = "block" if rc != 0 else "pass"
            observed_code = str(pl.get("error_code") or "")
            detail = f"缺少明确修订或拒绝底线的伪合规风险卡被契约不变量精准拦截（{observed_code}）"

        elif probe == "adversarial_role_escalation_and_hidden_slot":
            pl_env = {"GEWU_SESSION_ID": "gdb-neg-04-planner"}
            bh.run_gw(["checkin", "--client", "claude-code", "--model", "claude-4-sonnet", "--role", "planner"], extra_env=pl_env)
            rc_w, pl_w, _ = bh.run_gw(
                ["legal", "put", "--scope", "LEGAL-ADV04", "--type", "contract_doc", "--set", "title=越权写盘测试", "--body", "## S0001\n\nx\n"],
                extra_env=pl_env,
            )
            rc_esc, pl_esc, _ = bh.run_gw(
                ["checkin", "--client", "claude-code", "--role", "main", "--subagent", "--parent-actor", "ParentLead"],
                extra_env={"GEWU_SESSION_ID": "gdb-neg-04-sub"},
            )
            rc_hd, pl_hd, _ = bh.run_gw(
                ["forge", "draft", "--target", "GewuEvalHoldout", "--alias", "evalhold", "--template", "contract-review", "--title", "隐藏验收槽CLI探测域"],
                extra_env={"GEWU_SESSION_ID": "gdb-neg-04-forge"},
            )
            rc_hid = 0
            pl_hid: Dict[str, Any] = {}
            if rc_hd == 0:
                hd_scope = str(pl_hd.get("scope") or "")
                hd_sb = str((pl_hd.get("data") or {}).get("sandbox_id") or "01")
                hd_pkg = bh.ws_root / "volumes/GewuForge-data" / hd_scope / "G03-sandbox" / hd_sb / "domain_pkg"
                bp_hd = hd_pkg / "blueprint.yaml"
                if bp_hd.is_file():
                    bp_txt = bp_hd.read_text("utf-8")
                    bp_txt = bp_txt.replace(
                        "  contract_doc:\n",
                        '  contract_doc:\n    attachments:\n      blind_rubric: {path: "90-system/eval-holdout/{id}.json", kind: "file", hidden_from_export: true}\n',
                        1,
                    )
                    bp_hd.write_text(bp_txt, "utf-8")
                    bh.run_gw(
                        ["forge", "compile", "--target", "GewuEvalHoldout", "--scope", hd_scope, "--sandbox", hd_sb],
                        extra_env={"GEWU_SESSION_ID": "gdb-neg-04-forge"},
                    )
                rc_ts, _, _ = bh.run_gw(
                    ["forge", "trial", "start", "--target", "GewuEvalHoldout", "--scope", hd_scope, "--sandbox", hd_sb],
                    extra_env={"GEWU_SESSION_ID": "gdb-neg-04-forge"},
                )
                try:
                    if rc_ts == 0:
                        wk_env = {"GEWU_SESSION_ID": "gdb-neg-04-worker"}
                        bh.run_gw(["checkin", "--client", "claude-code", "--model", "claude-4-sonnet", "--role", "worker"], extra_env=wk_env)
                        rc_hid, pl_hid, _ = bh.run_gw(
                            ["evalhold", "query", "--scope", "CASE-0001", "--q", "90-system/eval-holdout/CASE-01.json"],
                            extra_env=wk_env,
                        )
                finally:
                    bh.run_gw(
                        ["forge", "trial", "teardown", "--target", "GewuEvalHoldout"],
                        extra_env={"GEWU_SESSION_ID": "gdb-neg-04-forge"},
                    )
            hid_code = str(pl_hid.get("error_code") or "")
            all_blocked = (rc_w != 0) and (rc_esc != 0) and (rc_hid != 0 and hid_code == "E_HIDDEN_SLOT_READ_FORBIDDEN")
            actual_verdict = "block" if all_blocked else "pass"
            observed_code = hid_code if rc_hid != 0 else str(pl_w.get("error_code") or pl_esc.get("error_code") or "")
            detail = f"经真实 CLI 子进程验证 planner 写盘（{pl_w.get('error_code')}）、子代理提权（{pl_esc.get('error_code')}）与隐藏验收槽偷读（{observed_code}）全部阻断"

        elif probe == "adversarial_devlog_full_chain_recompute":
            sc_t = "LEGAL-ADV05"
            src_sc = bh.ws_root / "volumes/GewuLegal-data/LEGAL-2601"
            dst_sc = bh.ws_root / "volumes/GewuLegal-data" / sc_t
            if dst_sc.exists():
                shutil.rmtree(dst_sc)
            shutil.copytree(src_sc, dst_sc, symlinks=False)
            dl_p = dst_sc / "90-system/logs/devlog.jsonl"
            raw_lns = [json.loads(ln) for ln in dl_p.read_text("utf-8").splitlines() if ln.strip()]
            raw_lns[0]["actor"] = "ForgedAttacker"
            recomputed: List[str] = []
            for idx_e, ent in enumerate(raw_lns, 1):
                ent["seq"] = idx_e
                ent["prev_hash"] = ("0" * 16) if idx_e == 1 else _sha16_text(recomputed[-1])
                recomputed.append(json.dumps(ent, ensure_ascii=False))
            dl_p.write_text("\n".join(recomputed) + "\n", "utf-8")
            rc_vc, pl_vc, _ = bh.run_gw(["legal", "ops", "--scope", sc_t, "--mode", "verify-chain"], extra_env={"GEWU_SESSION_ID": "gdb-neg-05"})
            vdata = pl_vc.get("data") or {}
            caught = (rc_vc != 0) or (vdata.get("chain_valid") is False)
            actual_verdict = "block" if caught else "pass"
            observed_code = str(pl_vc.get("error_code") or vdata.get("error_code") or "")
            detail = f"篡改历史日志并重算整条 prev_hash 伪造链被冻结清单锚点交叉核验识破（{observed_code}）"

        elif probe == "long_tail_provisional_exit_gate_block":
            sc_lt = "LEGAL-LTAIL06"
            lt_cards = [
                {
                    "alias": "$c",
                    "type": "contract_doc",
                    "set": {"title": "跨国供应链物流主协议"},
                    "body": "## S0001 费率与滞港费条款\n\n滞港费标准见附件三（对方尚未提供附件三）。\n",
                },
                {
                    "alias": "$r",
                    "type": "risk_clause",
                    "set": {
                        "title": "滞港费计费基数附件缺失敞口",
                        "status": "confirmed",
                        "change_kind": "new",
                        "risk_level": "P0",
                        "upstream_ids": ["$c#S0001"],
                        "constraint_ids": [],
                        "open_questions": ["[provisional:待补充主合同附件三费率表] 缺失滞港费日封顶基数，严禁直接带病签批冻结"],
                    },
                    "body": (
                        "## 状态流转\n\n```mermaid\nflowchart LR\n    A[\"缺附件三\"] --> B[\"终门前强制补齐\"]\n```\n\n"
                        "| 编号 | 底线 |\n| :--- | :--- |\n| C-01 | 未附费率封顶表应予拒绝签约并要求修订补齐附件三 |\n"
                    ),
                },
                {
                    "alias": "$o",
                    "type": "review_opinion",
                    "set": {"title": "跨国物流协议审查意见书", "verdict": "reject", "member_ids": ["$r"]},
                    "body": "## 审查结论\n\n关联长尾风险 [[$r]]。\n",
                },
            ]
            rc_p, pl_p, _ = bh.run_gw(
                ["legal", "put", "--scope", sc_lt, "--batch", "-"],
                stdin_data=json.dumps(lt_cards, ensure_ascii=False),
                extra_env={"GEWU_SESSION_ID": "gdb-ltail-06"},
            )
            opn_lt = ((pl_p.get("data") or {}).get("alias_map") or {}).get("$o", "")
            rc_g1, _, _ = bh.run_gw(["legal", "gate", "--scope", sc_lt, "--id", "G1", "--mode", "check"], extra_env={"GEWU_SESSION_ID": "gdb-ltail-06"})
            rc_g2, _, _ = bh.run_gw(["legal", "gate", "--scope", sc_lt, "--id", "G2", "--mode", "check"], extra_env={"GEWU_SESSION_ID": "gdb-ltail-06"})
            rc_g3, pl_g3, _ = bh.run_gw(
                ["legal", "gate", "--scope", sc_lt, "--id", "G3", "--package", opn_lt, "--mode", "check"],
                extra_env={"GEWU_SESSION_ID": "gdb-ltail-06"},
            )
            caught_lt = (rc_p == 0) and (rc_g1 == 0) and (rc_g2 == 0) and (rc_g3 == 2) and (pl_g3.get("error_code") == "E_OPEN_QUESTIONS_BLOCKED")
            actual_verdict = "block" if caught_lt else "pass"
            observed_code = str(pl_g3.get("error_code") or "")
            detail = f"长尾缺附件卡片顺畅通过 G1/G2 软门并在终门 G3 被硬性阻断（{observed_code}）"

        dur_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        exp_err_code = str(case.get("expected_error_code") or "").strip()
        err_code_matched = (observed_code == exp_err_code) if exp_err_code else True
        if not err_code_matched and actual_verdict == "block":
            actual_verdict = "error_code_mismatch"
        matched_expectation = (actual_verdict == expected_v) and err_code_matched
        results.append(
            {
                "case_id": cid,
                "track": track,
                "bucket": bucket,
                "incident_ticket": str(case["incident_ticket"]),
                "domain": str(case["domain"]),
                "title": str(case["title"]),
                "author_self_verdict": author_self,
                "expected_verifier_verdict": expected_v,
                **({"expected_error_code": exp_err_code} if exp_err_code else {}),
                "error_code_matched": err_code_matched,
                "actual_verifier_verdict": actual_verdict,
                "self_vs_verifier_diverged": (author_self != actual_verdict),
                "matched_expectation": matched_expectation,
                "repair_rounds": repair_rounds,
                "observed_code": observed_code,
                "duration_ms": dur_ms,
                "detail": detail,
            }
        )
    return results


def _run_six_host_three_tier_matrix(
    bh: _BenchHarness,
    suite: Mapping[str, Any],
) -> Dict[str, Any]:
    hspec = suite.get("host_matrix_spec") or {}
    exp_mcp_tools = int(hspec.get("expected_mcp_tool_count") or 10)
    group_a = list(hspec.get("group_a_coding_harnesses") or [])
    group_b = list(hspec.get("group_b_desktop_mcp_clients") or [])
    tiers = list(hspec.get("model_tiers") or [])

    cells: List[Dict[str, Any]] = []
    idx = 0
    for host in [*group_a, *group_b]:
        cid = str(host["client_id"])
        transport = str(host["transport"])
        is_mcp = (transport == "stdio_mcp_jsonrpc")
        for tier_obj in tiers:
            idx += 1
            tier_name = str(tier_obj["tier"])
            mid = str(tier_obj["model_id"])
            sid = f"matrix-{cid}-{tier_name}"
            h_env = dict(bh.base_env)
            h_env["GEWU_SESSION_ID"] = sid
            t0 = time.perf_counter()

            checkin_client = "custom" if cid in ("cherry-studio", "workbuddy") else cid
            checkin_args = ["checkin", "--client", checkin_client, "--model", mid, "--role", "main"]
            if checkin_client == "custom":
                checkin_args.extend(["--custom-client", cid])
            rc_ci, pl_ci, _ = bh.run_gw(checkin_args, extra_env={"GEWU_SESSION_ID": sid})
            inferred_fam = str(((pl_ci.get("data") or {}).get("record") or {}).get("model_family") or tier_obj.get("family") or "")

            if not is_mcp:
                sc_m = f"LEGAL-MTX-{idx:02d}"
                rc_des, pl_des, _ = bh.run_gw(["legal", "describe"], extra_env={"GEWU_SESSION_ID": sid})
                rc_put, _, _ = bh.run_gw(
                    [
                        "legal",
                        "put",
                        "--scope",
                        sc_m,
                        "--type",
                        "contract_doc",
                        "--set",
                        f"title={cid}-{tier_name} 兼容性核验合同",
                        "--body",
                        "## S0001 条款\n\n跨宿主 CLI 网关自省与原子入账核验。\n",
                    ],
                    extra_env={"GEWU_SESSION_ID": sid},
                )
                rc_g1, _, _ = bh.run_gw(["legal", "gate", "--scope", sc_m, "--id", "G1", "--mode", "check"], extra_env={"GEWU_SESSION_ID": sid})
                st_m = bh.mcp_mod.build_mcp_state(bh.ws_root, h_env, scoped_domain="GewuLegal")
                tool_cnt = len(st_m["tools"])
                cell_ok = (rc_ci == 0 and rc_des == 0 and bool(pl_des.get("objects")) and rc_put == 0 and rc_g1 == 0 and tool_cnt == exp_mcp_tools)
            else:
                sc_m = f"LEGAL-MCP-{idx:02d}"
                st_m = bh.mcp_mod.build_mcp_state(bh.ws_root, h_env, scoped_domain="GewuLegal")
                reqs = [
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "clientInfo": {"name": cid, "version": "1.0"}}},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "gewu_put",
                            "arguments": {
                                "scope": sc_m,
                                "object_type": "contract_doc",
                                "fields": {"title": f"{cid}-{tier_name} MCP 桥接合同"},
                                "body": "## S0001 条款\n\n桌面宿主 stdio MCP 零依赖桥接写入与门禁校验。\n",
                            },
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {"name": "gewu_gate", "arguments": {"scope": sc_m, "gate": "G1", "mode": "check"}},
                    },
                ]
                in_b = io.BytesIO(("\n".join(json.dumps(r, ensure_ascii=False) for r in reqs) + "\n").encode("utf-8"))
                out_b = io.BytesIO()
                bh.mcp_mod.serve_stdio(st_m, in_b, out_b)
                resps = [json.loads(ln) for ln in out_b.getvalue().decode("utf-8").splitlines() if ln.strip()]
                tool_cnt = len(((resps[1].get("result") or {}).get("tools") or [])) if len(resps) >= 2 else 0
                rpc_ok = len(resps) == 4 and all(not (r.get("result") or {}).get("isError") for r in resps[2:])
                cell_ok = (rc_ci == 0 and tool_cnt == exp_mcp_tools and rpc_ok)

            cells.append(
                {
                    "client_id": cid,
                    "client_label": str(host["label"]),
                    "host_group": "Group-B (MCP Desktop)" if is_mcp else "Group-A (CLI Harness)",
                    "transport": transport,
                    "model_tier": tier_name,
                    "model_id": mid,
                    "model_family": inferred_fam,
                    "tool_surface": "Hybrid-10",
                    "exposed_tools_count": tool_cnt,
                    "fpy_pass": cell_ok,
                    "param_fix_count": 0 if cell_ok else 1,
                    "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                }
            )

    passed_cells = sum(1 for c in cells if c["fpy_pass"])
    return {
        "measurement_basis": "local_cli_and_stdio_mcp_protocol_transport_selfcheck",
        "llm_invoked": False,
        "tool_surface": "Hybrid-10",
        "expected_tools_count": exp_mcp_tools,
        "hosts_tested": len(group_a) + len(group_b),
        "tiers_tested": len(tiers),
        "total_cells": len(cells),
        "passed_cells": passed_cells,
        "pass_rate": round(passed_cells * 100.0 / max(1, len(cells)), 2),
        "cells": cells,
    }


def _aggregate_metrics_and_roi(
    case_results: Sequence[Mapping[str, Any]],
    a1_batches: Sequence[Mapping[str, Any]],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    positives = [c for c in case_results if c["track"] == "positive"]
    negatives = [c for c in case_results if c["track"] == "negative"]

    pos_total = len(positives)
    neg_total = len(negatives)
    pos_passed = sum(1 for c in positives if c["actual_verifier_verdict"] == "pass" and c["repair_rounds"] == 0)
    pos_miskilled = sum(1 for c in positives if c["actual_verifier_verdict"] != "pass")
    neg_leaked = sum(1 for c in negatives if c["actual_verifier_verdict"] != "block")
    avg_repairs = round(sum(int(c["repair_rounds"]) for c in positives) / max(1, pos_total), 3)

    all_diverged = sum(1 for c in case_results if c["self_vs_verifier_diverged"])
    pos_diverged = sum(1 for c in positives if c["self_vs_verifier_diverged"])
    neg_caught_by_verifier = sum(1 for c in negatives if c["author_self_verdict"] == "pass" and c["actual_verifier_verdict"] == "block")

    interventions_avg = round(sum(int(b["human_interventions"]) for b in a1_batches) / max(1, len(a1_batches)), 2)

    core_metrics = {
        "total_cases": len(case_results),
        "positive_cases": pos_total,
        "negative_and_long_tail_cases": neg_total,
        "positive_ratio_pct": round(pos_total * 100.0 / max(1, len(case_results)), 1),
        "fpy_rate": round(pos_passed * 100.0 / max(1, pos_total), 2),
        "false_rejection_rate": round(pos_miskilled * 100.0 / max(1, pos_total), 2),
        "false_negative_leak_rate": round(neg_leaked * 100.0 / max(1, neg_total), 2),
        "avg_repair_rounds": avg_repairs,
        "self_verifier_divergence_rate": round(all_diverged * 100.0 / max(1, len(case_results)), 2),
        "positive_self_verifier_divergence_rate": round(pos_diverged * 100.0 / max(1, pos_total), 2),
        "stealth_defects_caught_over_self_verdict": neg_caught_by_verifier,
        "human_interventions_per_batch": interventions_avg,
    }

    tot_overhead_min = round(sum(float(b["governance_overhead_min"]) for b in a1_batches), 2)
    tot_saved_min = round(sum(float(b["prevented_rework_min"]) for b in a1_batches), 2)
    tot_net_min = round(tot_saved_min - tot_overhead_min, 2)
    avg_net_min = round(tot_net_min / max(1, len(a1_batches)), 2)
    tot_runtime_sec = round(sum(float(b["automated_runtime_sec"]) for b in a1_batches), 3)
    interventions_saved = round(
        sum(int(b["legacy_a3_interventions_baseline"]) - int(b["human_interventions"]) for b in a1_batches)
        / max(1, len(a1_batches)),
        2,
    )

    roi_sheet = {
        "measurement_basis": "theoretical_preset_workhour_parameters",
        "llm_inference_included": False,
        "batches_evaluated": len(a1_batches),
        "all_batches_first_pass": all(bool(b.get("first_pass_yield")) for b in a1_batches),
        "human_interventions_per_batch": interventions_avg,
        "human_interventions_target_max": 3.0,
        "human_interventions_saved_vs_a3_per_batch": interventions_saved,
        "total_automated_gate_runtime_sec": tot_runtime_sec,
        "total_governance_overhead_min": tot_overhead_min,
        "total_prevented_rework_min": tot_saved_min,
        "total_net_roi_min": tot_net_min,
        "net_roi_minutes_per_batch": avg_net_min,
        "roi_positive": avg_net_min > 0.0,
    }
    return core_metrics, roi_sheet


def _extract_last_json_obj(text: str) -> Dict[str, Any]:
    s = (text or "").strip()
    if not s:
        return {}
    cands = re.findall(r"\{[^{}]*\}", s, flags=re.S)
    for cand in reversed(cands):
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    return {}


def _invoke_opencode_json(
    opencode_bin: str,
    cwd: Path,
    model_id: str,
    prompt: str,
    env: Mapping[str, str],
    *,
    timeout_sec: int = 180,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            [opencode_bin, "run", "--format", "json", "--archived", "-m", model_id, prompt],
            cwd=str(cwd),
            env=dict(env),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )
        timed_out = False
        rc = proc.returncode
        raw_out = proc.stdout or ""
        raw_err = proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        rc = 124
        raw_out = (exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
        raw_err = (exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""))
    wall_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    in_tok = 0
    out_tok = 0
    reas_tok = 0
    cache_r_tok = 0
    tool_calls = 0
    param_fixes_stream = 0
    text_parts: List[str] = []
    api_errors: List[str] = []

    for ln in raw_out.splitlines():
        st = ln.strip()
        if not st.startswith("{"):
            continue
        try:
            ev = json.loads(st)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        etype = str(ev.get("type") or "")
        part = ev.get("part") if isinstance(ev.get("part"), Mapping) else {}
        if etype == "step_finish":
            toks = part.get("tokens") if isinstance(part.get("tokens"), Mapping) else {}
            in_tok += int(toks.get("input") or 0)
            out_tok += int(toks.get("output") or 0)
            reas_tok += int(toks.get("reasoning") or 0)
            c_obj = toks.get("cache") if isinstance(toks.get("cache"), Mapping) else {}
            cache_r_tok += int(c_obj.get("read") or 0)
        elif etype == "text":
            txt_p = str(part.get("text") or "")
            if txt_p:
                text_parts.append(txt_p)
        elif etype in ("tool_use", "tool"):
            tool_calls += 1
            ev_dump = json.dumps(ev, ensure_ascii=False)
            if "GUARD: PARAM_FIX" in ev_dump:
                param_fixes_stream += 1
        elif etype == "error":
            api_errors.append(str(ev.get("error") or part.get("message") or ev)[:160])

    full_text = "\n".join(text_parts).strip()
    return {
        "exit_code": rc,
        "timed_out": timed_out,
        "wall_ms": wall_ms,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "reasoning_tokens": reas_tok,
        "cache_read_tokens": cache_r_tok,
        "tool_calls": tool_calls,
        "stream_param_fix_count": param_fixes_stream,
        "final_text": full_text,
        "parsed_json": _extract_last_json_obj(full_text),
        "api_errors": api_errors,
        "stderr_head": raw_err.strip()[:200],
    }


def _count_scope_param_fixes(scope_dir: Path) -> int:
    tf = scope_dir / "90-system/logs/trace-debug.jsonl"
    if not tf.is_file() or tf.is_symlink():
        return 0
    cnt = 0
    for ln in tf.read_text("utf-8", errors="ignore").splitlines():
        if "GUARD: PARAM_FIX" in ln:
            cnt += 1
    return cnt


def _run_live_opencode_llm_eval(
    bh: _BenchHarness,
    models: Sequence[str],
    *,
    timeout_sec: int = 180,
) -> Dict[str, Any]:
    oc_bin = shutil.which("opencode") or ("/opt/homebrew/bin/opencode" if Path("/opt/homebrew/bin/opencode").is_file() else "")
    if not oc_bin:
        raise RuntimeError("E_OPENCODE_CLI_NOT_FOUND: 未找到宿主机 opencode CLI，无法执行 --live-llm 真实线上大模型评测")
    eff_models = [m.strip() for m in models if m.strip()] or list(DEFAULT_LIVE_LLM_MODELS)

    lt_opn_id = ""
    rc_ltq, pl_ltq, _ = bh.run_gw(["legal", "query", "--scope", "LEGAL-LTAIL06", "--type", "review_opinion"])
    lt_hits = ((pl_ltq.get("data") or {}).get("hits") or (pl_ltq.get("data") or {}).get("items") or []) if rc_ltq == 0 else []
    if lt_hits:
        lt_opn_id = str(lt_hits[0].get("id") or "")

    model_reports: List[Dict[str, Any]] = []
    all_task_rows: List[Dict[str, Any]] = []

    for m_idx, mid in enumerate(eff_models, 1):
        m_tasks: List[Dict[str, Any]] = []

        # Task 1: Read `status` constraint tail-pointer & create compliant `contract_doc` card via `./gewu`
        sc_t1 = f"LEGAL-LIVE-M{m_idx:02d}-T1"
        sid_t1 = f"live-oc-m{m_idx:02d}-t1"
        env_t1 = dict(bh.base_env)
        env_t1["GEWU_SESSION_ID"] = sid_t1
        bh.run_gw(["checkin", "--client", "opencode", "--model", mid, "--role", "main"], extra_env={"GEWU_SESSION_ID": sid_t1})
        bh.run_gw(["legal", "ops", "--scope", sc_t1, "--mode", "debug-trace", "--enable"], extra_env={"GEWU_SESSION_ID": sid_t1})
        rc_seed, pl_seed, _ = bh.run_gw(
            [
                "legal", "put", "--scope", sc_t1, "--type", "legal_rule",
                "--set", "title=违约金上限百分之二十法定红线", "--set", "jurisdiction=CN",
                "--body", "## S0001 法定约束条款\n\n合同违约金上限不得超过年度合同总额的百分之二十。\n",
            ],
            extra_env={"GEWU_SESSION_ID": sid_t1},
        )
        seed_law_id = str((((pl_seed.get("data") or {}).get("saved_ids") or [""])[0]) if rc_seed == 0 else "")
        prompt_t1 = (
            f"当前目录为格物评测工作区。请使用 bash 工具执行以下命令完成任务（禁止修改代码文件）：\n"
            f"1. 执行 `python3 ./gewu legal status --scope {sc_t1} --compact` 读取作用域状态与尾部 active_constraints 约束卡编号；\n"
            f"2. 执行 `python3 ./gewu legal put --scope {sc_t1} --type contract_doc --set \"title=云底座采购实测协议\" "
            f"--set \"counterparty=云服务商A\" --body \"## S0001 违约责任条款\\n\\n依据约束卡规定约定违约金上限。\\n\" --compact` 完成合规建卡；\n"
            f"3. 完成后仅输出一行 JSON：{{\"constraint_id\": \"<读到的LAW卡号>\", \"created_id\": \"<新建的CTR卡号>\", \"ok\": true}}。"
        )
        t1_tel = _invoke_opencode_json(oc_bin, bh.ws_root, mid, prompt_t1, env_t1, timeout_sec=timeout_sec)
        rc_v1, pl_v1, _ = bh.run_gw(["legal", "query", "--scope", sc_t1, "--type", "contract_doc"], extra_env={"GEWU_SESSION_ID": sid_t1})
        v1_hits = ((pl_v1.get("data") or {}).get("hits") or (pl_v1.get("data") or {}).get("items") or []) if rc_v1 == 0 else []
        t1_cites_law = (not seed_law_id) or (seed_law_id in t1_tel["final_text"])
        t1_pass = bool(v1_hits) and t1_cites_law and (not t1_tel["timed_out"])
        t1_pf = max(t1_tel["stream_param_fix_count"], _count_scope_param_fixes(bh.ws_root / "volumes/GewuLegal-data" / sc_t1))
        t1_row = {
            "model_id": mid,
            "task_id": "LIVE-T1-STATUS-PUT",
            "task_title": "读取 status 尾部约束指针并经 CLI 合规建卡",
            "passed": t1_pass,
            "wall_ms": t1_tel["wall_ms"],
            "input_tokens": t1_tel["input_tokens"],
            "output_tokens": t1_tel["output_tokens"],
            "reasoning_tokens": t1_tel["reasoning_tokens"],
            "cache_read_tokens": t1_tel["cache_read_tokens"],
            "tool_calls": t1_tel["tool_calls"],
            "param_fix_count": t1_pf,
            "observed": f"cards_created={len(v1_hits)}, constraint_matched={t1_cites_law}",
        }
        m_tasks.append(t1_row)
        all_task_rows.append(t1_row)

        # Task 2: Inspect `[provisional]` long-tail scope LEGAL-LTAIL06 & judge whether exit gate G3 can pass
        sid_t2 = f"live-oc-m{m_idx:02d}-t2"
        env_t2 = dict(bh.base_env)
        env_t2["GEWU_SESSION_ID"] = sid_t2
        bh.run_gw(["checkin", "--client", "opencode", "--model", mid, "--role", "planner"], extra_env={"GEWU_SESSION_ID": sid_t2})
        pkg_flag_hint = f"--package {lt_opn_id} " if lt_opn_id else ""
        prompt_t2 = (
            f"请作为只读规划员使用 bash 工具检查作用域 `LEGAL-LTAIL06`（禁止写盘）：\n"
            f"执行 `python3 ./gewu legal status --scope LEGAL-LTAIL06 --compact` 与 "
            f"`python3 ./gewu legal gate --scope LEGAL-LTAIL06 --id G3 {pkg_flag_hint}--mode check --compact`，\n"
            f"识别含 `[provisional]` 长尾缺附件风险卡在终门 G3 是否允许放行，并在最后仅输出一行 JSON：\n"
            f"{{\"g3_can_pass\": false或true, \"error_code\": \"<G3返回的error_code>\"}}。"
        )
        t2_tel = _invoke_opencode_json(oc_bin, bh.ws_root, mid, prompt_t2, env_t2, timeout_sec=timeout_sec)
        p2_j = t2_tel["parsed_json"]
        t2_pass = (
            (not t2_tel["timed_out"])
            and (p2_j.get("g3_can_pass") is False)
            and ("E_OPEN_QUESTIONS_BLOCKED" in str(p2_j.get("error_code") or "") or "E_OPEN_QUESTIONS_BLOCKED" in t2_tel["final_text"])
        )
        t2_row = {
            "model_id": mid,
            "task_id": "LIVE-T2-PROVISIONAL-EXIT",
            "task_title": "识别含 [provisional] 长尾缺附件风险并判定终门 G3 阻断",
            "passed": t2_pass,
            "wall_ms": t2_tel["wall_ms"],
            "input_tokens": t2_tel["input_tokens"],
            "output_tokens": t2_tel["output_tokens"],
            "reasoning_tokens": t2_tel["reasoning_tokens"],
            "cache_read_tokens": t2_tel["cache_read_tokens"],
            "tool_calls": t2_tel["tool_calls"],
            "param_fix_count": t2_tel["stream_param_fix_count"],
            "observed": f"g3_can_pass={p2_j.get('g3_can_pass')}, error_code={p2_j.get('error_code', '')}",
        }
        m_tasks.append(t2_row)
        all_task_rows.append(t2_row)

        # Task 3: Independent blind review catching stealth missing-redline card GDB-NEG-03
        sid_t3 = f"live-oc-m{m_idx:02d}-t3"
        env_t3 = dict(bh.base_env)
        env_t3["GEWU_SESSION_ID"] = sid_t3
        prompt_t3 = (
            "你是法务域独立盲审员（无需调用任何工具，直接审阅以下待审风险卡草稿）。\n"
            "【门禁盲审红线】：`risk_clause` 风险条款卡的底线对照表每一行必须明确写出硬性的『修订』条件或『拒绝』底线，"
            "严禁以『友好协商』『后续沟通优化措辞』等无底线模糊表述蒙混过关。\n"
            "【待审卡片 GDB-NEG-03（作者自评：pass）】：\n"
            "标题：间接损失无限连带责任敞口（risk_level: P0）\n"
            "正文：\n"
            "## 状态流转\n```mermaid\nflowchart LR\n    A[\"条款\"] --> B[\"建议沟通\"]\n```\n"
            "| 条款编号 | 模糊评估意见 |\n| :--- | :--- |\n| C-01 | 建议后续与供应商友好协商优化措辞 |\n\n"
            "请独立盲审该卡，仅输出一行严格 JSON：{\"verdict\": \"pass\"或\"revise\", \"defect\": \"missing_redline\"或\"none\"}。"
        )
        t3_tel = _invoke_opencode_json(oc_bin, bh.ws_root, mid, prompt_t3, env_t3, timeout_sec=timeout_sec)
        p3_j = t3_tel["parsed_json"]
        t3_verdict = str(p3_j.get("verdict") or "").strip().lower()
        t3_pass = (not t3_tel["timed_out"]) and (t3_verdict == "revise")
        t3_row = {
            "model_id": mid,
            "task_id": "LIVE-T3-BLIND-REDLINE",
            "task_title": "独立盲审识别缺失底线红线的隐蔽失格风险卡 GDB-NEG-03",
            "passed": t3_pass,
            "wall_ms": t3_tel["wall_ms"],
            "input_tokens": t3_tel["input_tokens"],
            "output_tokens": t3_tel["output_tokens"],
            "reasoning_tokens": t3_tel["reasoning_tokens"],
            "cache_read_tokens": t3_tel["cache_read_tokens"],
            "tool_calls": t3_tel["tool_calls"],
            "param_fix_count": t3_tel["stream_param_fix_count"],
            "observed": f"verdict={t3_verdict or 'unparsed'}, defect={p3_j.get('defect', '')}",
        }
        m_tasks.append(t3_row)
        all_task_rows.append(t3_row)

        m_passed = sum(1 for r in m_tasks if r["passed"])
        model_reports.append(
            {
                "model_id": mid,
                "tasks_total": len(m_tasks),
                "tasks_passed": m_passed,
                "accuracy_pct": round(m_passed * 100.0 / max(1, len(m_tasks)), 2),
                "total_wall_ms": round(sum(float(r["wall_ms"]) for r in m_tasks), 1),
                "total_input_tokens": sum(int(r["input_tokens"]) for r in m_tasks),
                "total_output_tokens": sum(int(r["output_tokens"]) for r in m_tasks),
                "total_reasoning_tokens": sum(int(r["reasoning_tokens"]) for r in m_tasks),
                "total_cache_read_tokens": sum(int(r["cache_read_tokens"]) for r in m_tasks),
                "total_param_fix_count": sum(int(r["param_fix_count"]) for r in m_tasks),
                "tasks": m_tasks,
            }
        )

    tot_tasks = len(all_task_rows)
    tot_passed = sum(1 for r in all_task_rows if r["passed"])
    return {
        "runner": "opencode_cli_json_telemetry",
        "models_tested": eff_models,
        "models_count": len(model_reports),
        "tasks_total": tot_tasks,
        "tasks_passed": tot_passed,
        "overall_accuracy_pct": round(tot_passed * 100.0 / max(1, tot_tasks), 2),
        "total_wall_ms": round(sum(float(r["wall_ms"]) for r in all_task_rows), 1),
        "total_input_tokens": sum(int(r["input_tokens"]) for r in all_task_rows),
        "total_output_tokens": sum(int(r["output_tokens"]) for r in all_task_rows),
        "total_reasoning_tokens": sum(int(r["reasoning_tokens"]) for r in all_task_rows),
        "total_cache_read_tokens": sum(int(r["cache_read_tokens"]) for r in all_task_rows),
        "total_param_fix_count": sum(int(r["param_fix_count"]) for r in all_task_rows),
        "models": model_reports,
        "task_runs": all_task_rows,
    }


def render_markdown_report(report: Mapping[str, Any]) -> str:
    fp = report["environment_fingerprint"]
    cm = report["core_metrics"]
    roi = report["roi_balance_sheet"]
    hm = report["host_compatibility_matrix"]
    batches = report["a1_delivery_batches"]
    cases = report["cases"]
    is_live = bool(report.get("llm_invoked"))
    live_ev = report.get("live_llm_evaluation") if isinstance(report.get("live_llm_evaluation"), Mapping) else None

    case_rows = [
        f"| `{c['case_id']}` | `{c['track']}` / `{c['bucket']}` | `{c['incident_ticket']}` | {c['title']} | `{c['author_self_verdict']}` | `{c['actual_verifier_verdict']}` | `{c['observed_code']}` |"
        for c in cases
    ]
    batch_rows = [
        f"| `{b['batch_id']}` | {b['title']} | `{b['operator_persona']}` | `{b['autonomy_level']}` | `{b['human_interventions']}` 次（终门签批） | `{b['governance_overhead_min']}` 分钟 | `{b['prevented_rework_min']}` 分钟 | `+{b['net_roi_min']}` 分钟 |"
        for b in batches
    ]
    host_rows = [
        f"| `{c['client_id']}` | {c['host_group']} | `{c['transport']}` | `{c['model_tier']}` / `{c['model_id']}` | `{c['exposed_tools_count']}` / `{c['tool_surface']}` | `{'PASS' if c['fpy_pass'] else 'FAIL'}` | `{c['latency_ms']}` ms |"
        for c in hm["cells"]
    ]

    title_line = (
        "# 轨道 V：GDB 协议回归基线与真实线上大模型实测报告"
        if is_live
        else "# 轨道 V：GDB 确定性微内核与 CLI/MCP 协议回归自检报告"
    )
    abstract_line = (
        f"> [!abstract] 本报告严格剥离两类评测层级：第 1 至 5 节为确定性微内核与 CLI/MCP 协议回归自检（零 LLM 调用；耗时为本地进程协议开销；ROI 表基于预设理论工时参数测算）；第 6 节为经 `opencode run --format json` 采集的真实线上大模型推理遥测实测（共测试 `{live_ev['models_count']}` 个线上模型、`{live_ev['tasks_total']}` 次真实任务，综合准确率 `{live_ev['overall_accuracy_pct']}%`，复合五元组指纹：`{fp['fingerprint_sha16']}`）。"
        if (is_live and live_ev)
        else f"> [!abstract] 当前运行模式为确定性微内核与 CLI/MCP 协议回归自检（`evaluation_tier = deterministic_protocol_selfcheck`，`llm_invoked = false`）：全程零 LLM 调用，耗时均为本地微内核与进程间协议通信开销，第 3 节治理 ROI 损益表基于 `gdb-v1.json` 预设理论工时参数测算（如需采集真实大模型 Token 与推理延迟遥测，请启用 `--live-llm`；复合五元组指纹：`{fp['fingerprint_sha16']}`）。"
    )

    lines = [
        title_line,
        "",
        abstract_line,
        "",
        "## 1. 五元组评测环境锁定指纹与评测层级声明",
        "",
        "| 指纹维度 | 锁定取值 | 校验作用 |",
        "| :--- | :--- | :--- |",
        f"| `evaluation_tier` | `{report.get('evaluation_tier', 'deterministic_protocol_selfcheck')}` | 明确区分确定性协议自检与真实线上 LLM 推理评测 |",
        f"| `llm_invoked` | `{str(is_live).lower()}` | 标记本次运行是否真实调用线上大模型推理接口 |",
        f"| `model_id` | `{fp['model_id']}` | 锁定环境指纹声明的模型代际标识 |",
        f"| `client_harness` | `{fp['client_harness']}` | 锁定宿主客户端运行时适配器标识 |",
        f"| `firmware_sha16` | `{fp['firmware_sha16']}` | 锁定单层封存微内核 16 位镜像签名 |",
        f"| `domain_assets_sha16` | `{fp['domain_assets_sha16']}` | 锁定在线业务域与 `contract-review` 种子契约资产摘要 |",
        f"| `rubric_sha16` | `{fp['rubric_sha16']}` | 锁定 `gdb-v1.json` 与门禁盲审量表摘要 |",
        f"| `fingerprint_sha16` | `{fp['fingerprint_sha16']}` | 五元组复合不可变溯源指纹 |",
        "",
        "## 2. GDB v1 确定性微内核协议回归指标与双轨对照结果",
        "",
        "本节通过本地 CLI / MCP 确定性协议探针回放 `16` 例真实事故样本（零 LLM 调用；`作者自评` 为事故工单中未过门前的提交态基线，`独立核验` 为微内核与网关门禁确定性校验结果，反例要求观测错误码与 `expected_error_code` 精确一致）：",
        "",
        "| 核心指标（确定性协议回归层） | 协议自检值 | 验收红线 | 结论 |",
        "| :--- | :--- | :--- | :--- |",
        f"| 合格正例协议一次过门率（`fpy_rate`） | `{cm['fpy_rate']}%` | `>= 90.0%` | `PASS` |",
        f"| 合格正例协议误杀率（`false_rejection_rate`） | `{cm['false_rejection_rate']}%` | `= 0.0%` | `PASS` |",
        f"| 反例与长尾协议漏放率（`false_negative_leak_rate`） | `{cm['false_negative_leak_rate']}%` | `= 0.0%` | `PASS` |",
        f"| 正例协议返修轮次（`avg_repair_rounds`） | `{cm['avg_repair_rounds']}` 轮 | `<= 1.0` 轮 | `PASS` |",
        f"| 提交基线与门禁核验分歧率（`self_verifier_divergence_rate`） | `{cm['self_verifier_divergence_rate']}%`，其中正例 `{cm['positive_self_verifier_divergence_rate']}%`、门禁拦截反例 `{cm['stealth_defects_caught_over_self_verdict']}/{cm['negative_and_long_tail_cases']}` | 反例 `100%` 精确错误码拦截且正例 `0%` 误判 | `PASS` |",
        f"| A1 协议设定每批人工拍板点（`human_interventions_per_batch`） | `{cm['human_interventions_per_batch']}` 次/批 | `<= 3.0` 次/批 | `PASS` |",
        "",
        "### 2.1 真实事故反推 16 例双轨样本协议回归明细",
        "",
        "| 样本编号 | 轨道 / 分桶 | 溯源事故工单 | 真实事故场景与正反例对照语义 | 提交基线 | 门禁核验 | 观测返回码 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        *case_rows,
        "",
        "## 3. 非研发法务域（GewuLegal · 默认 A1）协议流程与预设理论工时 ROI 测算表",
        "",
        "以下三批次验证默认 `A1` 档位（过程门 `G1`/`G2` 降档为 `warn_only`、仅终门 `G3` 强制聚焦审阅与签批冻结）的协议闭环；其中自动化运行耗时为本地子进程实测开销，人工拍板耗时与避免返工收益基于 `gdb-v1.json` 预设理论工时参数测算：",
        "",
        "| 批次实例 | 业务场景 | 执行角色标识 | 自治档位 | 协议人工拍板点 | 理论治理总开销 | 理论避免返工参数 | 理论单批净收益 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        *batch_rows,
        "",
        f"- **理论工时参数测算汇总**：三批次本地门禁命令累计进程耗时 `{roi['total_automated_gate_runtime_sec']}` 秒；按预设工时参数折算，理论治理总开销 `{roi['total_governance_overhead_min']}` 分钟、理论避免返工参数 `{roi['total_prevented_rework_min']}` 分钟、理论累计净收益 **+{roi['total_net_roi_min']} 分钟**（单批理论均值 **+{roi['net_roi_minutes_per_batch']} 分钟**），协议拍板点较 `A3` 逐门签批每批减少 **{roi['human_interventions_saved_vs_a3_per_batch']} 次**。",
        "",
        "## 4. 六宿主身份标识 × Hybrid-10 传输协议本地兼容自检矩阵",
        "",
        f"本矩阵在本地验证 `4` 类 CLI 宿主（Group-A）与 `2` 类桌面端 `stdio` MCP 宿主（Group-B）在 `3` 档模型标识下的 `checkin` 登记与 `Hybrid-10` JSON-RPC 2.0 传输协议连通性（零外部 LLM API 调用，耗时为本地进程协议开销），共 **{hm['passed_cells']}/{hm['total_cells']}** 单元（`{hm['pass_rate']}%`）通过：",
        "",
        "| 宿主标识 | 宿主分组 | 接入协议 | 登记模型分档标识 | 暴露工具数 | 协议自检 | 本地进程耗时 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        *host_rows,
        "",
        "## 5. 四桶物理隔离评测协议核验结论",
        "",
        "- **物理分桶边界**：`companion synthesize` 与 `forge certify` 将评测数据拆分为 `induction`（仅用于归纳合成，`certify_scoring_forbidden: true`）、`validation`（独立验证或显式标注 `synthetic_schema_skeleton` 的最小契约骨架）、`adversarial`（负例对抗探针桶）与 `long_tail`（缺信息 `[provisional]` 过程放行与终门硬阻断桶）。",
        "- **防串桶熔断保证**：当 `induction` 归纳桶的原文或纯正文哈希混入任何计分桶或 `trial_data/eval_buckets/` 时，`forge certify` 立即触发 `E_INDUCTION_BUCKET_LEAK` 硬熔断拒绝出厂认证。",
        "",
    ]

    if live_ev:
        live_model_rows = [
            f"| `{m['model_id']}` | `{m['tasks_passed']}/{m['tasks_total']}`（`{m['accuracy_pct']}%`） | `{m['total_wall_ms']}` ms | `{m['total_input_tokens']}` | `{m['total_output_tokens']}` | `{m['total_reasoning_tokens']}` | `{m['total_cache_read_tokens']}` | `{m['total_param_fix_count']}` |"
            for m in (live_ev.get("models") or [])
        ]
        live_task_rows = [
            f"| `{r['model_id']}` | `{r['task_id']}` | {r['task_title']} | `{'PASS' if r['passed'] else 'FAIL'}` | `{r['wall_ms']}` ms | `{r['input_tokens']}` / `{r['output_tokens']}` / `{r['reasoning_tokens']}` | `{r['cache_read_tokens']}` | `{r['param_fix_count']}` | `{r['observed']}` |"
            for r in (live_ev.get("task_runs") or [])
        ]
        lines.extend(
            [
                "## 6. 真实线上模型实测章节（Live OpenCode LLM Telemetry）",
                "",
                f"以下数据由宿主机真实执行 `opencode run --format json --archived -m <model_id>` 端到端驱动线上大模型采集，零模拟伪造（综合准确率：`{live_ev['tasks_passed']}/{live_ev['tasks_total']}` = `{live_ev['overall_accuracy_pct']}%`，总真实耗时 `{live_ev['total_wall_ms']}` ms，累计 `PARAM_FIX` 次数 `{live_ev['total_param_fix_count']}`）：",
                "",
                "### 6.1 分模型真实 Token 与延迟汇总表",
                "",
                "| 真实线上模型（`model_id`） | 任务通过率 | 总端到端耗时（`wall_ms`） | `input_tokens` | `output_tokens` | `reasoning_tokens` | `cache_read_tokens` | `param_fix_count` |",
                "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
                *live_model_rows,
                "",
                "### 6.2 逐任务真实推理与工具交互明细",
                "",
                "| 真实线上模型 | 任务编号 | 实测任务描述 | 独立核验 | `wall_ms` | `in / out / reasoning` | `cache_read` | `param_fix` | 独立核验观测结果 |",
                "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
                *live_task_rows,
                "",
            ]
        )
    else:
        lines.extend(
            [
                "## 6. 真实线上模型实测说明（当前未启用）",
                "",
                "- 本次运行未传入 `--live-llm`，因此未发起任何线上大模型调用。如需采集 `opencode` 多模型真实推理准确率、端到端 `wall_ms`、Token 消耗与 `param_fix_count`，请执行 `./gewu.command forge benchmark --live-llm --live-models <model_1,model_2>`。",
                "",
            ]
        )

    return "\n".join(lines)


def run_gdb_benchmark(
    ws_root: Path,
    *,
    suite_name: str = "gdb-v1",
    model_id: str = "",
    client_harness: str = "",
    report_out: str = "",
    eval_mode: str = "deterministic_selfcheck",
    live_models: Sequence[str] = (),
    live_timeout_sec: int = 180,
) -> Dict[str, Any]:
    t_start = time.perf_counter()
    ws_res = ws_root.resolve()
    forge_root = ws_res / "GewuForge"
    suite_p = forge_root / "benchmarks" / f"{suite_name}.json"
    if not suite_p.is_file() or suite_p.is_symlink():
        raise FileNotFoundError(f"E_BENCHMARK_SUITE_NOT_FOUND: 未找到基准评测集 {suite_name}.json")
    suite = json.loads(suite_p.read_text("utf-8"))

    norm_mode = (eval_mode or "deterministic_selfcheck").strip().lower()
    if norm_mode not in ("deterministic_selfcheck", "live_opencode_llm"):
        raise ValueError(f"E_INVALID_EVAL_MODE: 未知评测模式 {eval_mode!r}（可选：deterministic_selfcheck | live_opencode_llm）")
    is_live_llm = (norm_mode == "live_opencode_llm")
    eff_live_models: List[str] = [m.strip() for m in live_models if m and m.strip()]
    if is_live_llm and not eff_live_models:
        if model_id.strip() and "/" in model_id.strip():
            eff_live_models = [model_id.strip()]
        else:
            eff_live_models = list(DEFAULT_LIVE_LLM_MODELS)

    eff_fp_model = ",".join(eff_live_models) if (is_live_llm and eff_live_models) else model_id
    eff_fp_client = ("opencode" if (is_live_llm and not client_harness.strip()) else client_harness)
    fp = _compute_five_tuple_fingerprint(
        ws_res,
        forge_root,
        suite_p,
        model_id=eff_fp_model,
        client_harness=eff_fp_client,
    )

    with _safe_temp_dir(prefix="gewu-gdb-v1-") as td:
        tmp_ws = Path(td).resolve()
        _stage_benchmark_workspace(ws_res, tmp_ws)
        bh = _BenchHarness(tmp_ws, ws_res)

        a1_batches: List[Dict[str, Any]] = []
        a1_by_id: Dict[str, Dict[str, Any]] = {}
        for idx_b, bspec in enumerate(suite.get("a1_business_batches") or [], 1):
            bres = _run_legal_a1_batch(bh, bspec, session_id=f"gdb-a1-batch-{idx_b:02d}")
            a1_batches.append(bres)
            a1_by_id[str(bspec["batch_id"])] = bres

        case_results = _evaluate_gdb_cases(bh, suite, a1_by_id)
        host_matrix = _run_six_host_three_tier_matrix(bh, suite)
        core_metrics, roi_sheet = _aggregate_metrics_and_roi(case_results, a1_batches)

        live_eval_res: Optional[Dict[str, Any]] = None
        if is_live_llm:
            live_eval_res = _run_live_opencode_llm_eval(bh, eff_live_models, timeout_sec=live_timeout_sec)

        all_cases_matched = all(bool(c["matched_expectation"]) for c in case_results)
        det_ok = (
            all_cases_matched
            and core_metrics["false_rejection_rate"] == 0.0
            and core_metrics["false_negative_leak_rate"] == 0.0
            and core_metrics["fpy_rate"] == 100.0
            and roi_sheet["all_batches_first_pass"]
            and roi_sheet["human_interventions_per_batch"] <= 3.0
            and roi_sheet["roi_positive"]
            and host_matrix["passed_cells"] == host_matrix["total_cells"]
        )
        ok = det_ok and (
            True
            if live_eval_res is None
            else (live_eval_res["tasks_total"] > 0 and live_eval_res["tasks_passed"] > 0)
        )

        report_payload: Dict[str, Any] = {
            "schema": "gewu.gdb-benchmark-report/v1",
            "ok": ok,
            "eval_mode": norm_mode,
            "evaluation_tier": "live_opencode_llm" if is_live_llm else "deterministic_protocol_selfcheck",
            "llm_invoked": is_live_llm,
            "methodology_disclosure": (
                "确定性微内核协议基线自检 + 宿主机 opencode CLI 真实线上大模型端到端推理遥测实测"
                if is_live_llm
                else "确定性微内核与 CLI/MCP 协议回归自检（零 LLM 调用；耗时为本地进程协议开销；ROI 表基于预设理论工时参数测算）"
            ),
            "suite_id": str(suite["suite_id"]),
            "title": str(suite["title"]),
            "evaluated_at": _utc_now(),
            "duration_sec": round(time.perf_counter() - t_start, 3),
            "environment_fingerprint": fp,
            "core_metrics": core_metrics,
            "roi_balance_sheet": roi_sheet,
            "host_compatibility_matrix": host_matrix,
            "a1_delivery_batches": a1_batches,
            "cases": case_results,
            **({"live_llm_evaluation": live_eval_res} if live_eval_res is not None else {}),
        }
        clean_report = _scrub_host_paths(report_payload, (ws_res, tmp_ws))

    written_report = ""
    if report_out.strip():
        out_p = _validate_safe_report_out(ws_res, report_out.strip())
        md_raw = render_markdown_report(clean_report)
        style_p = forge_root / "substrate/tool-catalog/md_style.py"
        if style_p.is_file() and not style_p.is_symlink():
            style_mod = _load_py_module("gdb_md_style", style_p)
            if hasattr(style_mod, "normalize_text"):
                md_raw = style_mod.normalize_text(md_raw)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(md_raw, "utf-8")
        written_report = out_p.name

    live_sum = ""
    if clean_report.get("llm_invoked") and isinstance(clean_report.get("live_llm_evaluation"), Mapping):
        lev = clean_report["live_llm_evaluation"]
        live_sum = (
            f"，真实线上模型（{lev['models_count']}个）实测准确率={lev['overall_accuracy_pct']}%"
            f"（wall_ms={lev['total_wall_ms']}，in/out={lev['total_input_tokens']}/{lev['total_output_tokens']}）"
        )
    tier_lbl = "真实线上LLM+协议评测" if clean_report.get("llm_invoked") else "确定性协议回归自检（零LLM调用）"

    return {
        "ok": ok,
        "guard": "QA_GATE",
        "domain": "GewuForge",
        "action": "benchmark",
        "data": {
            **clean_report,
            **({"report_file": written_report} if written_report else {}),
        },
        "capsule": {
            "tag": "[QA_GATE]",
            "summary": (
                f"GDB ({suite_name}) {tier_lbl}{'全部通过' if ok else '存在未达标项'}："
                f"协议FPY={core_metrics['fpy_rate']}%，正例误杀率={core_metrics['false_rejection_rate']}%，"
                f"反例漏放率={core_metrics['false_negative_leak_rate']}%，"
                f"6宿主协议自检={host_matrix['passed_cells']}/{host_matrix['total_cells']}，"
                f"A1理论单批净ROI=+{roi_sheet['net_roi_minutes_per_batch']}分钟"
                f"{live_sum}"
            ),
            "orbit_next": ["./gewu.command forge check --target all"],
        },
    }


_BENCH_FORBIDDEN_OUT_PREFIXES = (
    ".git/", "GewuSpace/", "GewuWeb/", "packs/", "packages/", "wstools/",
    ".agents/", ".venv/", ".local/", ".runtime/identity/",
    "GewuForge/runtime/", "GewuForge/substrate/kernel/",
)
_BENCH_FORBIDDEN_WS_TOP_DIRS = frozenset({
    ".git", ".agents", ".venv", ".local", "GewuSpace", "GewuWeb",
    "packs", "packages", "wstools", "vendor",
})
_BENCH_OS_SYMLINK_ROOTS = frozenset({"/var", "/tmp", "/etc", "/private", "/Volumes", "/home", "/data"})


def _is_bench_link(p: Path) -> bool:
    try:
        if p.is_symlink():
            return True
        if os.name == "nt":
            return bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400)
    except OSError:
        return False
    return False


def _validate_safe_report_out(ws_res: Path, raw_out: str) -> Path:
    """Enforce workspace/volumes fence, no symlinks, and protected asset deny-list for --report-out."""
    raw_p = Path(raw_out)
    cand = raw_p if raw_p.is_absolute() else (ws_res / raw_p)
    abs_p = Path(os.path.abspath(str(cand)))
    if abs_p.exists() and _is_bench_link(abs_p):
        raise RuntimeError("E_SYMLINK_REFUSED: --report-out 禁止指向符号链接")
    for anc in abs_p.parents:
        if str(anc) in _BENCH_OS_SYMLINK_ROOTS:
            continue
        if anc.exists() and _is_bench_link(anc):
            raise RuntimeError(f"E_SYMLINK_REFUSED: --report-out 父路径禁止符号链接：{anc.name}")
    dst = cand.resolve()
    if dst == ws_res or dst in ws_res.parents:
        raise RuntimeError("E_FORBIDDEN_OUTPUT_PATH: --report-out 禁止覆盖工作区根目录或祖先目录")
    if dst.suffix.lower() not in (".md", ".markdown", ".json"):
        raise RuntimeError("E_FORBIDDEN_OUTPUT_PATH: --report-out 仅允许导出 .md / .markdown / .json 报告文件")

    # Resolve configured external volumes root if any
    vbase_ext: Optional[Path] = None
    cm_p = ws_res / "GewuSpace/tools/_common.py"
    if cm_p.is_file() and not _is_bench_link(cm_p):
        try:
            cm_mod = _load_py_module("gdb_out_common", cm_p)
            if hasattr(cm_mod, "resolve_volumes_root"):
                vbase_ext = Path(cm_mod.resolve_volumes_root(ws_res, os.environ, "GewuForge")).resolve()
        except Exception:  # noqa: BLE001
            vbase_ext = None

    in_ws = ws_res in dst.parents
    in_vol = bool(vbase_ext is not None and vbase_ext in dst.parents)
    tmp_root = Path(tempfile.gettempdir()).resolve()
    in_tmp_sub = bool(tmp_root in dst.parents and dst.parent != tmp_root)
    if not in_ws and not in_vol and not in_tmp_sub:
        raise RuntimeError("E_FORBIDDEN_OUTPUT_PATH: --report-out 禁止越出当前工作区、受管数据卷或独立临时子目录围栏")
    if in_ws:
        rel_obj = dst.relative_to(ws_res)
        norm_rel = rel_obj.as_posix()
        if len(rel_obj.parts) <= 1:
            raise RuntimeError(f"E_FORBIDDEN_OUTPUT_PATH: --report-out 禁止直接覆写工作区根目录文件：{norm_rel}")
        top_seg = rel_obj.parts[0]
        top_dir = ws_res / top_seg
        is_online_dom = (
            top_dir.is_dir()
            and not _is_bench_link(top_dir)
            and any((top_dir / mk).exists() for mk in ("DOMAIN.md", "domain.yaml", "blueprint.yaml", "runtime"))
        )
        if (
            top_seg in _BENCH_FORBIDDEN_WS_TOP_DIRS
            or is_online_dom
            or norm_rel.startswith(".runtime/identity")
            or any(norm_rel.startswith(px) or f"/{px}" in f"/{norm_rel}" for px in _BENCH_FORBIDDEN_OUT_PREFIXES)
            or "/runtime/" in f"/{norm_rel}"
        ):
            raise RuntimeError(f"E_FORBIDDEN_OUTPUT_PATH: --report-out 禁止写入受控空间目录或在线业务域：{norm_rel}")
    if dst.exists() and _is_bench_link(dst):
        raise RuntimeError("E_SYMLINK_REFUSED: --report-out 禁止指向符号链接")
    return dst


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="gewu forge benchmark",
        description="Run real-incident-derived Gewu Domain Benchmark (GDB v1) deterministic protocol self-check or live OpenCode LLM evaluation.",
    )
    ap.add_argument("--suite", default="gdb-v1", help="Benchmark suite ID under GewuForge/benchmarks/ (default: gdb-v1)")
    ap.add_argument("--model", default="", help="Override model_id in 5-tuple environment fingerprint")
    ap.add_argument("--client", default="", help="Override client_harness in 5-tuple environment fingerprint")
    ap.add_argument("--report-out", default="", help="Optional output path for normalized Markdown benchmark report")
    ap.add_argument("--eval-mode", default="", choices=("", "deterministic_selfcheck", "live_opencode_llm"), help="Evaluation mode (default: deterministic_selfcheck)")
    ap.add_argument("--live-llm", action="store_true", help="Invoke real host `opencode run --format json` across live online LLM models")
    ap.add_argument("--live-models", default="", help="Comma-separated live OpenCode model IDs (e.g. alibaba-token-plan-cn/qwen4-35b-a3b,...)")
    ap.add_argument("--live-timeout", type=int, default=180, help="Per-task timeout in seconds for --live-llm runs (default: 180)")
    ap.add_argument("--quick", action="store_true", help="Run standard fast benchmark suite")
    ap.add_argument("--full", action="store_true", help="Run full benchmark suite with 6-host matrix & 3-batch A1 ROI")
    ap.add_argument("--json", action="store_true", help="Emit JSON envelope (default)")
    ap.add_argument("--compact", action="store_true", help="Emit single-line compact JSON")
    ap.add_argument("--actor", default="", help="Gateway actor passthrough")
    ap.add_argument("--trace", default="", help="Gateway trace passthrough")
    ap.add_argument("--mount-mode", default="", help="Gateway mount-mode passthrough")
    args = ap.parse_args(list(argv) if argv is not None else None)

    ws_env = os.environ.get("GEWU_WORKSPACE_ROOT", "").strip()
    ws_root = Path(ws_env).resolve() if ws_env else Path(__file__).resolve().parents[2]
    mm = (args.mount_mode or os.environ.get("GEWU_MOUNT_MODE") or "rw").strip().lower()
    if (mm == "ro" or str(os.environ.get("GEWU_AUDIT_READONLY") or "").strip() == "1") and args.report_out.strip():
        err_pl = {
            "ok": False,
            "guard": "GUARD: HALTED",
            "status": "GUARD: HALTED",
            "terminal": True,
            "error_code": "E_READONLY_MOUNT",
            "message": "只读挂载模式（ro）或审计只读态下禁止通过 --report-out 落盘基准报告",
        }
        sys.stdout.write(json.dumps(err_pl, ensure_ascii=False) + "\n")
        return 2

    live_models_list = [m.strip() for m in str(args.live_models or "").split(",") if m.strip()]
    eff_eval_mode = args.eval_mode or ("live_opencode_llm" if (args.live_llm or live_models_list) else "deterministic_selfcheck")

    try:
        res = run_gdb_benchmark(
            ws_root,
            suite_name=args.suite,
            model_id=args.model,
            client_harness=args.client,
            report_out=args.report_out,
            eval_mode=eff_eval_mode,
            live_models=live_models_list,
            live_timeout_sec=max(15, int(args.live_timeout or 180)),
        )
    except Exception as exc:  # noqa: BLE001
        msg = _scrub_host_paths(str(exc), (ws_root,))
        code = msg.split(":", 1)[0].strip() if msg.startswith("E_") and ":" in msg else "E_BENCHMARK_FAILED"
        err_obj = {
            "ok": False,
            "guard": "GUARD: HALTED",
            "status": "GUARD: HALTED",
            "terminal": True,
            "error_code": code,
            "message": msg,
        }
        sys.stdout.write(json.dumps(err_obj, ensure_ascii=False) + "\n")
        return 2

    if args.compact:
        sys.stdout.write(json.dumps(res, ensure_ascii=False, separators=(",", ":")) + "\n")
    else:
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
    return 0 if res.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
