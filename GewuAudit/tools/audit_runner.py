#!/usr/bin/env python3
# gewu-budget: heavy
"""GewuAudit runner (`./gewu.command audit run`): pluggable read-only scanners persisted via GewuAudit microkernel."""
from __future__ import annotations
import argparse, hashlib, json, os, re, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

_TOOLS_DIR = Path(__file__).resolve().parent
sys.path[:0] = [str(p) for p in (_TOOLS_DIR, _TOOLS_DIR.parents[1] / "packs", _TOOLS_DIR.parents[1] / "GewuSpace/tools/std-ops", _TOOLS_DIR.parents[1] / "GewuForge/substrate/tool-catalog") if p.is_dir()]

import audit_checks_compliance as _comp  # noqa: E402
import audit_checks_copilot as _cop  # noqa: E402
import audit_checks_naming as _nam  # noqa: E402
import audit_checks_security as _sec  # noqa: E402
try: import tool_sdk as _tsdk  # noqa: E402
except ImportError: _tsdk = None  # type: ignore[assignment]

_VALID_PROFILES = ("space-compliance", "prompt-injection", "supply-chain", "exfil-and-acl", "common-cause", "naming-clarity", "copilot-forensics", "all", "custom")
_ABS_UNIX_RE = re.compile(r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var/folders|Volumes|mnt)/[^\s\"'<>|]+")
_ABS_WIN_RE = re.compile(r"(?<![A-Za-z0-9_])(?:[A-Za-z]:\\(?:Users|Windows|Program Files|Temp|tmp|opt|var)\\)[^\s\"'<>|]+")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _redact(obj: Any, ws: Path) -> Any:
    if isinstance(obj, dict): return {k: _redact(v, ws) for k, v in obj.items()}
    if isinstance(obj, list): return [_redact(v, ws) for v in obj]
    if not isinstance(obj, str): return obj
    s = obj
    for raw, tok in ((str(ws.resolve()), "<workspace>"), (os.path.realpath(ws), "<workspace>"), (str(Path.home().resolve()), "<host-home>")):
        if raw and len(raw) > 3 and raw in s: s = s.replace(raw, tok)
    return _ABS_WIN_RE.sub("<redacted-path>", _ABS_UNIX_RE.sub("<redacted-path>", s))


def _dedupe_and_number(findings: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    seen, sev_ord, uniq = set(), {"P0": 0, "P1": 1, "P2": 2, "INFO": 3}, []
    for f in findings:
        k = (f.get("code"), f.get("target"), f.get("path"), f.get("detail"))
        if k not in seen:
            seen.add(k); uniq.append(dict(f))
    uniq.sort(key=lambda x: (sev_ord.get(str(x.get("severity")), 9), str(x.get("target")), str(x.get("code"))))
    for i, f in enumerate(uniq, 1): f["id"] = f"AUD-{i:03d}"
    return uniq


def _render_report_md(rep: Mapping[str, Any]) -> str:
    c = rep["counts"]
    lines = [
        f"# 格物专项安全合规审计报告（{rep['audit_id']}）", "", "> [!IMPORTANT]",
        f"> **专题**：`{rep['audit_profile']}` · **风险评级**：`{rep['risk_level']}` · **综合评分**：`{rep['score']}/100` · **结论**：`{'通过' if rep['audit_passed'] else '存在 P0/P1 阻断项需整改'}`",
        "", "## 1. 审计总览", "", "| 维度 | 结果 |", "| :--- | :--- |",
        f"| 审计对象 ID | `{rep.get('scope') or rep['audit_id']}` |", f"| 审计专题 | `{rep['audit_profile']}` |",
        f"| 审计目标 | `{rep['target']}` |", f"| 审计时间（UTC） | `{rep['audited_at']}` |",
        f"| 问题统计 | `P0={c['P0']}` · `P1={c['P1']}` · `P2={c['P2']}` · `INFO={c['INFO']}`（共 `{c['total']}` 项） |",
        "", "## 2. 受检主体计分板", "", "```mermaid", "flowchart LR", f"    ROOT[\"GewuAudit ({rep['audit_profile']} Score {rep['score']}/100)\"]",
    ]
    for idx, sc in enumerate(rep["domain_scorecards"], 1):
        lines.append(f"    ROOT --> T{idx}[\"{sc['target']} ({sc['status']}: P0={sc['P0']}, P1={sc['P1']}, P2={sc['P2']})\"]")
    lines.extend(["```", "", "| 受检主体 | 状态 | P0 | P1 | P2 |", "| :--- | :---: | :---: | :---: | :---: |"])
    lines.extend(f"| `{sc['target']}` | `{sc['status']}` | {sc['P0']} | {sc['P1']} | {sc['P2']} |" for sc in rep["domain_scorecards"])
    lines.extend(["", "## 3. 发现清单与整改建议", ""])
    if not rep["findings"]: lines.append("本次专项审计未发现异常，全部受检主体满足基线。")
    else: lines.extend(f"- **`{f['id']}` · `{f['severity']}` · `{f['code']}`**（主体：`{f['target']}` · 路径：`{f['path']}`）：{f['title']} — {f['detail']}｜整改：{f['remediation']}" for f in rep["findings"])
    return "\n".join(lines) + "\n"


def _render_remediation_md(rep: Mapping[str, Any]) -> str:
    lines = [f"# 整改行动清单（{rep['audit_id']}）", "", f"> 专题：`{rep['audit_profile']}` · 目标：`{rep['target']}` · 评分：`{rep['score']}/100`", ""]
    lines.extend(["- [x] 本次专项审计零异常，无需整改。"] if not rep["findings"] else [f"- [ ] `[{f['severity']}][{f['target']}]` `{f['id']}` {f['title']}（`{f['path']}`）— {f['remediation']}" for f in rep["findings"]])
    return "\n".join(lines) + "\n"


def _call_audit_kernel(ws: Path, args: Sequence[str], *, stdin_text: str = "") -> Tuple[int, Dict[str, Any]]:
    dom_dir = Path(__file__).resolve().parents[1]
    env = {**os.environ, "GEWU_WORKSPACE_ROOT": str(ws), "GEWU_CARTRIDGE_PATH": str(dom_dir)}
    proc = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", str(dom_dir / "runtime/kernel/cli.py"), *args], input=stdin_text, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=30, check=False)
    try: return proc.returncode, json.loads(proc.stdout.strip())
    except json.JSONDecodeError: return proc.returncode, {"ok": False, "error": (proc.stderr or proc.stdout).strip()[:300]}


def _persist_via_kernel(ws: Path, rep: Dict[str, Any], *, explicit_scope: str, actor: str, title: str) -> str:
    init_args = ["ops", "--mode", "init-scope", "--title", title, "--profile", rep["audit_profile"], "--target", rep["target"], "--actor", actor, *(["--scope", explicit_scope] if explicit_scope else [])]
    rc_i, res_i = _call_audit_kernel(ws, init_args)
    if rc_i != 0 or not res_i.get("ok"): raise RuntimeError(f"E_AUDIT_PERSIST_FAILED: 无法初始化审计对象：{res_i.get('message') or res_i}")
    sid = str((res_i.get("data") or {}).get("scope_id") or res_i.get("scope") or "").strip()
    rep["scope"] = sid
    rep_md, rem_md = _render_report_md(rep), _render_remediation_md(rep)
    fnd_ops = [{"type": "finding", "set": {"title": f"{f['id']} {f['title']}"[:72], "status": "open", "severity": f["severity"], "category": f["category"], "code": f["code"], "target_domain": f["target"], "target_path": f["path"], "remediation": f["remediation"], "audit_profile": rep["audit_profile"]}, "body": f"# {f['id']} · {f['title']}\n\n- 级别：`{f['severity']}` · 主体：`{f['target']}` · 路径：`{f['path']}`\n- 详情：{f['detail']}\n- 整改建议：{f['remediation']}\n"} for f in rep["findings"][:50]]
    if fnd_ops:
        rc_f, res_f = _call_audit_kernel(ws, ["put", "--scope", sid, "--batch", "-", "--actor", actor], stdin_text=json.dumps(fnd_ops, ensure_ascii=False))
        if rc_f != 0 or not res_f.get("ok"): raise RuntimeError(f"E_AUDIT_PERSIST_FAILED: 写入 FND 发现卡片失败：{res_f.get('message') or res_f}")
    if _tsdk is None:
        sys.path[:0] = [str(p) for p in (ws / "packs", ws / "GewuSpace/tools/std-ops", ws / "GewuForge/substrate/tool-catalog") if p.is_dir()]
        import tool_sdk as _tsdk_rt  # noqa: E402
    else:
        _tsdk_rt = _tsdk
    dom_dir = Path(__file__).resolve().parents[1]
    sr, _, _, sdir, edir = _tsdk_rt.resolve_scope_root(dom_dir, sid)
    wb_py = next((p for p in (_TOOLS_DIR / "workbench.py", ws / "GewuSpace/tools/std-ops/workbench.py", ws / "GewuForge/substrate/tool-catalog/workbench.py") if p.is_file()), _TOOLS_DIR / "workbench.py")
    env_wb = {**os.environ, "GEWU_WORKSPACE_ROOT": str(ws), "GEWU_CARTRIDGE_PATH": str(dom_dir)}
    p_open = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", str(wb_py), "open", "--scope", sid, "--title", "audit-stage", "--actor", actor], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env_wb, timeout=15, check=False)
    if p_open.returncode != 0: raise RuntimeError(f"E_AUDIT_PERSIST_FAILED: 无法打开审计草稿台：{(p_open.stderr or p_open.stdout).strip()[:200]}")
    wb_meta = json.loads(p_open.stdout.strip()).get("data") or {}
    wb_id, wb_rel = str(wb_meta["id"]), str(wb_meta["rel_dir"])
    try:
        wb_dir = _tsdk_rt.resolve_workbench_dir(sr, wb_id, sdir)
        _tsdk_rt.atomic_write_sandbox(sr, wb_dir / "audit-report.json", json.dumps(rep, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir)
        _tsdk_rt.atomic_write_sandbox(sr, wb_dir / "remediation.md", rem_md, system_dir=sdir, exports_dir=edir)
        c = rep["counts"]
        rpt_op = [{"type": "report", "set": {"title": title, "status": ("verified" if rep["audit_passed"] else "open"), "audit_profile": rep["audit_profile"], "target_scope": rep["target"], "risk_level": rep["risk_level"], "score": int(rep["score"]), "p0_count": int(c["P0"]), "p1_count": int(c["P1"]), "p2_count": int(c["P2"])}, "body": rep_md, "attach": {"report_json": f"{wb_rel}/audit-report.json", "remediation_md": f"{wb_rel}/remediation.md"}}]
        rc_r, res_r = _call_audit_kernel(ws, ["put", "--scope", sid, "--batch", "-", "--actor", actor], stdin_text=json.dumps(rpt_op, ensure_ascii=False))
        if rc_r != 0 or not res_r.get("ok"): raise RuntimeError(f"E_AUDIT_PERSIST_FAILED: 写入 RPT 报告卡片失败：{res_r.get('message') or res_r}")
    finally:
        subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", str(wb_py), "close", "--scope", sid, "--id", wb_id], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env_wb, timeout=15, check=False)
    return sid


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="GewuAudit pluggable security & compliance baseline auditor.")
    for fl, kw in (("--profile", dict(default="space-compliance", choices=_VALID_PROFILES)), ("--target", dict(default="all")), ("--scope", dict(default="")), ("--title", dict(default="")), ("--actor", dict(default="")), ("--mount-mode", dict(default="")), ("--trace", dict(default=""))):
        ap.add_argument(fl, **kw)
    ap.add_argument("--no-report", action="store_true"); ap.add_argument("--strict", action="store_true")
    args = ap.parse_args(list(argv) if argv is not None else None)
    ws = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or Path(__file__).resolve().parents[2]).resolve()
    actor = args.actor.strip() or os.environ.get("GEWU_ACTOR", "").strip() or "AuditAgent"
    if (args.mount_mode or os.environ.get("GEWU_MOUNT_MODE") or "rw").strip().lower() == "ro" and not args.no_report:
        sys.stdout.write(json.dumps({"ok": False, "error_code": "E_READONLY_MOUNT", "message": "只读挂载模式（ro）禁止落盘审计对象（请传入 --no-report 执行零写盘巡检）"}, ensure_ascii=False) + "\n"); return 2
    if args.profile != "custom" and os.environ.get("GEWU_AUDIT_READONLY", "").strip() != "1":
        sys.stdout.write(json.dumps({"ok": False, "error_code": "E_AUDIT_AUTHORIZATION_REQUIRED", "message": "跨域只读审计须经统一网关 ./gewu.command audit run 且在 GewuSpace/policies/governance.yaml 声明 audit_readonly_domains 授权"}, ensure_ascii=False) + "\n"); return 2
    canon_target, eval_targets, eval_doms, avail = _comp.resolve_audit_targets(ws, args.target, args.profile)
    if not canon_target:
        sys.stdout.write(json.dumps({"ok": False, "status": "GUARD: PARAM_FIX", "terminal": False, "error_code": "E_TARGET_NOT_FOUND", "message": f"未在工作区找到审计目标 '{args.target}'（可选：all | GewuSpace | {', '.join(avail) or '无在线域'}）", "requested_target": args.target, "evaluated_targets": [], "audit_passed": False, "exit_code": 2}, ensure_ascii=False, indent=2) + "\n"); return 2
    raw_findings, seen_targets, checker_results, checker_error = [], list(eval_targets), [], False
    checks = [
        ("space-compliance", True, lambda: _comp.run_space_compliance_checks(ws, canon_target)),
        ("prompt-injection", True, lambda: _sec.run_prompt_injection_checks(ws, canon_target)),
        ("supply-chain", True, lambda: _sec.run_supply_chain_checks(ws, canon_target)),
        ("exfil-and-acl", True, lambda: _sec.run_exfil_and_acl_checks(ws, canon_target)),
        ("common-cause", True, lambda: _sec.run_common_cause_checks(ws, canon_target)),
        ("naming-clarity", True, lambda: _nam.run_naming_clarity_checks(ws, canon_target)),
        ("copilot-forensics", True, lambda: _cop.run_copilot_forensics_checks(ws, canon_target)),
    ]
    for cname, in_all, cfn in checks:
        if args.profile != cname and not (args.profile == "all" and in_all): continue
        try:
            res = cfn()
            items, extra_t = res if isinstance(res, tuple) else (res, [])
            seen_targets.extend(t for t in extra_t if t not in seen_targets)
            raw_findings.extend(items)
            st = "FAIL" if any(x.get("severity") in ("P0", "P1") for x in items) else ("WARN" if any(x.get("severity") == "P2" for x in items) else "PASS")
            checker_results.append({"checker": cname, "status": st, "findings": len(items)})
        except Exception as exc:  # noqa: BLE001
            checker_error = True; checker_results.append({"checker": cname, "status": "ERROR", "error": _redact(str(exc), ws)})
    findings = _dedupe_and_number(raw_findings)
    seen_targets.extend(f["target"] for f in findings if f["target"] not in seen_targets)
    uniq_tgts = list(dict.fromkeys(seen_targets))
    counts = {"P0": 0, "P1": 0, "P2": 0, "INFO": 0, "total": len(findings)}
    for f in findings:
        if f["severity"] in counts: counts[f["severity"]] += 1
    score = 0 if checker_error else max(0, 100 - 25 * counts["P0"] - 10 * counts["P1"] - 3 * counts["P2"])
    risk = "critical" if (counts["P0"] or checker_error) else ("high" if counts["P1"] else ("medium" if counts["P2"] else "clean"))
    passed = (not checker_error) and bool(uniq_tgts) and (counts["P0"] == 0 and counts["P1"] == 0)
    scorecards = [{"target": t, "status": "FAIL" if (p0 or p1) else ("WARN" if p2 else "PASS"), "P0": p0, "P1": p1, "P2": p2} for t in uniq_tgts for p0, p1, p2 in [(sum(x["severity"] == "P0" and x["target"] == t for x in findings), sum(x["severity"] == "P1" and x["target"] == t for x in findings), sum(x["severity"] == "P2" and x["target"] == t for x in findings))]]
    now_iso = _utc_now()
    aud_id = f"AUDIT-{now_iso.replace(':', '').replace('-', '')}-{hashlib.sha256(json.dumps(findings, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()[:8]}"
    rep: Dict[str, Any] = _redact({"schema": "gewu.audit-report/v2", "audit_id": aud_id, "audit_profile": args.profile, "audited_at": now_iso, "audited_by": actor, "target": canon_target, "requested_target": args.target, "evaluated_targets": uniq_tgts, "checker_results": checker_results, "audit_passed": passed, "risk_level": risk, "score": score, "counts": counts, "audited_domains": list(dict.fromkeys([*eval_doms, *(t for t in uniq_tgts if t != "GewuSpace" and not t.startswith(("packs/", ".")))])), "domain_scorecards": scorecards, "remediation_summary": list(dict.fromkeys(f"[{f['severity']}][{f['target']}] {f['remediation']}" for f in findings))[:15], "findings": findings}, ws)
    sid = ""
    if not args.no_report:
        try: sid = _persist_via_kernel(ws, rep, explicit_scope=args.scope.strip(), actor=actor, title=(args.title.strip() or f"{args.profile} 专项审计（target={args.target}）"))
        except RuntimeError as exc:
            sys.stdout.write(json.dumps({"ok": False, "error_code": "E_AUDIT_PERSIST_FAILED", "message": str(exc)}, ensure_ascii=False) + "\n"); return 2
    out = {"ok": (passed if (args.strict or checker_error) else True), "guard": "QA_GATE" if passed else "DELIVERY_GATE", "domain": "GewuAudit", "scope": sid or "*", "action": "run", "data": {**rep, **({"object_uri": f"vol://GewuAudit/{sid}", "report_json": f"vol://GewuAudit/{sid}/G02-reports/audit-report.json", "remediation_md": f"vol://GewuAudit/{sid}/G02-reports/remediation.md"} if sid else {"report_persisted": False})}, "capsule": {"tag": "[QA_GATE]" if passed else "[AUDIT_ALERT]", "summary": f"GewuAudit 专项审计完成（专题={args.profile}，目标={args.target}，评分={score}/100，风险={risk}，P0={counts['P0']} / P1={counts['P1']} / P2={counts['P2']}）" + (f"，已归档至 vol://GewuAudit/{sid}" if sid else "（--no-report 未落盘）"), "orbit_next": [f"./gewu.command audit status --scope {sid}"] if sid else ["./gewu.command space doctor"]}}
    if args.strict and not passed: out["error_code"] = "E_AUDIT_STRICT_FAILED"
    sys.stdout.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
    return 0 if out["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
