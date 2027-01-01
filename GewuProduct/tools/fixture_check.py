#!/usr/bin/env python3
# gewu-budget: heavy
"""Stateless DAT dual-set fixture & JSON Schema validator, masked acceptance-inputs exporter & elastic blind acceptance receipt drafter."""
from __future__ import annotations
import argparse, datetime, hashlib, json, os, re, sys
from pathlib import Path

sys.path[:0] = [str(p) for _d in (Path(__file__).resolve().parent,) for p in (_d, _d.parents[1] / "packs", _d.parents[1] / "GewuSpace/tools/std-ops", _d.parents[1] / "GewuForge/substrate/tool-catalog") if p.is_dir()]
import tool_sdk

_DAT_RE, _SPEC_RE, COLD_STS, _NEG_KINDS = re.compile(r"^DAT-(?:[0-9]{4,}|[0-9a-f]{6,12})$"), re.compile(r"^SPEC-(?:[0-9]{4,}|[0-9a-f]{6,12})$"), frozenset({"offline", "retired", "declined", "superseded"}), frozenset({"negative", "reject", "error"})
SKIP_SEG = frozenset({"release", "reviews", "tours", "_inactive", "G01-dropzone", "G03-slices", "G04-figures", "M01-decision", "M02-workbench", "M03-exports", "S10-system", "10-origin", "30-slices", "35-slice-tags", "40-figures", "45-figure-tags"})
_sha16_obj, _sha16_bytes = (lambda obj: hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]), (lambda b: hashlib.sha256(b).hexdigest()[:16])


def _guard_hidden_acceptance(ws: Path | None = None, actor: str = "") -> None:
    if os.environ.get("GEWU_ACTOR_ROLE", "").strip().lower() in ("worker", "planner") or os.environ.get("GEWU_LINEAGE_HAS_WRITER", "").strip() == "1": raise ValueError("E_HIDDEN_SLOT_READ_FORBIDDEN: 写手/规划及写手派生角色禁止直接探测隐藏 acceptance 验收答案")
    act = str(actor or os.environ.get("GEWU_ACTOR") or "").strip()
    sp_p = (ws / ".runtime/identity/sessions.json") if ws else None
    if act and sp_p and sp_p.is_file() and not sp_p.is_symlink():
        try: sess = (json.loads(sp_p.read_text("utf-8")).get("sessions") or {})
        except Exception: sess = {}
        for rec in (sess.values() if isinstance(sess, dict) else ()):
            if isinstance(rec, dict) and str(rec.get("actor") or "").strip() == act and (str(rec.get("role") or "").strip().lower() in ("worker", "planner") or bool(rec.get("lineage_has_writer"))):
                raise ValueError("E_HIDDEN_SLOT_READ_FORBIDDEN: 写手/规划及写手派生角色禁止直接探测隐藏 acceptance 验收答案")


def _safe_pattern_ok(pat: str, val: str = "") -> bool:
    if len(pat) > 256 or re.search(r"\([^)]*[+*][^)]*\)[+*?{]", pat): raise ValueError(f"E_UNSAFE_REGEX: 拒绝过长或含嵌套量词的高危正则 {pat[:48]!r}")
    return bool(re.search(pat, val))


def _audit_schema_patterns(obj: object) -> None:
    if isinstance(obj, dict):
        if isinstance(obj.get("pattern"), str): _safe_pattern_ok(obj["pattern"])
        for v in obj.values(): _audit_schema_patterns(v)
    elif isinstance(obj, list):
        for v in obj: _audit_schema_patterns(v)


def _val_id(raw: str, pat: re.Pattern[str], lbl: str) -> str:
    if not pat.fullmatch(s := str(raw or "").strip()): raise ValueError(f"E_BOUNDARY_ESCAPE: 非法 {lbl} 编号 {raw!r}")
    return s


def _type_ok(t: str, v: object) -> bool:
    return ((v is None) if t == "null" else isinstance(v, bool)) if t in ("null", "boolean") else ((isinstance(v, int if t == "integer" else (int, float)) and not isinstance(v, bool)) if t in ("integer", "number") else ((t == "string" and isinstance(v, str)) or (t == "array" and isinstance(v, list)) or (t == "object" and isinstance(v, dict))))


def _check_schema(sch: object, val: object, path: str = "$") -> list[str]:
    if not isinstance(sch, dict): return []
    for ck, fn in (("allOf", all), ("anyOf", any), ("oneOf", lambda xs: sum(1 for x in xs if x) == 1)):
        if isinstance(sch.get(ck), list) and sch[ck] and not fn(not _check_schema(sub, val, path) for sub in sch[ck]): return [f"{path}: 未满足 {ck} 契约分支"]
    tps = ([str(x) for x in sch["type"]] if isinstance(sch["type"], list) else [str(sch["type"])]) if sch.get("type") is not None else []
    if tps and not any(_type_ok(t, val) for t in tps): return [f"{path}: 类型不匹配（期望 {tps}，实测 {type(val).__name__}）"]
    errs: list[str] = []
    if "const" in sch and val != sch["const"]: errs.append(f"{path}: 须等于常量 {sch['const']!r}")
    if isinstance(sch.get("enum"), list) and val not in sch["enum"]: errs.append(f"{path}: 取值 {val!r} 不在枚举 {sch['enum']} 内")
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        if sch.get("minimum") is not None and val < float(sch["minimum"]): errs.append(f"{path}: 小于 minimum {sch['minimum']}")
        if sch.get("maximum") is not None and val > float(sch["maximum"]): errs.append(f"{path}: 大于 maximum {sch['maximum']}")
    elif isinstance(val, str):
        if (sch.get("minLength") is not None and len(val) < int(sch["minLength"])) or (sch.get("maxLength") is not None and len(val) > int(sch["maxLength"])): errs.append(f"{path}: 字符串长度越界")
        if sch.get("pattern") and not _safe_pattern_ok(str(sch["pattern"]), val): errs.append(f"{path}: 未匹配正则 {sch['pattern']!r}")
    elif isinstance(val, list):
        if (sch.get("minItems") is not None and len(val) < int(sch["minItems"])) or (sch.get("maxItems") is not None and len(val) > int(sch["maxItems"])): errs.append(f"{path}: 数组长度越界")
        if isinstance(sch.get("items"), dict): [errs.extend(_check_schema(sch["items"], it, f"{path}[{i}]")) for i, it in enumerate(val)]
    elif isinstance(val, dict):
        errs.extend(f"{path}: 缺少必填字段 '{rk}'" for rk in (sch.get("required") or []) if str(rk) not in val)
        props = sch.get("properties") if isinstance(sch.get("properties"), dict) else {}
        for pk, pv in val.items():
            if pk in props: errs.extend(_check_schema(props[pk], pv, f"{path}.{pk}"))
            elif sch.get("additionalProperties") is False: errs.append(f"{path}: 存在未声明附加字段 '{pk}'")
            elif isinstance(sch.get("additionalProperties"), dict): errs.extend(_check_schema(sch["additionalProperties"], pv, f"{path}.{pk}"))
    return errs


def _expected_subschema(sch: dict[str, object] | None) -> dict[str, object] | None:
    if not isinstance(sch, dict) or not sch: return None
    return (sch.get("expected") if isinstance(sch.get("expected"), dict) else None) if ("type" not in sch and ("input" in sch or "expected" in sch)) else (props["expected"] if (isinstance(props := sch.get("properties"), dict) and {"input", "expected"} <= set(props) and isinstance(props.get("expected"), dict)) else sch)


def _validate_cases_schema(sch: dict[str, object], cases: list[dict[str, object]], role: str) -> None:
    _audit_schema_patterns(sch)
    dual_top = "type" not in sch and ("input" in sch or "expected" in sch)
    dual_props = not dual_top and ({"input", "expected"} <= set(sch.get("properties") or {}))
    for c in cases:
        cid, is_neg, errs = str(c.get("id") or "?"), str(c.get("kind") or "").lower() in _NEG_KINDS, []
        if dual_top:
            if isinstance(sch.get("input"), dict): errs.extend((["$.input: 预期拒绝但通过了 input Schema"] if not ie else []) if (ie := _check_schema(sch["input"], c.get("input"), "$.input"), is_neg and c.get("expect_schema_reject"))[1] else ie)
            if isinstance(sch.get("expected"), dict): errs.extend(_check_schema(sch["expected"], c.get("expected"), "$.expected"))
        else: errs.extend(_check_schema(sch, {"input": c.get("input"), "expected": c.get("expected")} if dual_props else c.get("expected"), "$"))
        if errs: raise ValueError(f"E_SCHEMA_MISMATCH: {role} 用例 {cid} 违反 schema.json 契约：{errs[0]}")


def cmd_template() -> dict[str, object]:
    return {"schema": "gewu.dat-fixture/v2", "cases": [{"id": "C-01", "kind": "positive", "input": {"amount": 100}, "expected": {"allowed": True}}, {"id": "C-02", "kind": "negative", "input": {"amount": -1}, "expected": {"allowed": False, "error": "invalid_amount"}, "match": {"mode": "subset", "ignore_keys": ["trace_id"], "schema_check": True}}]}


def cmd_validate(sroot: Path, scope: str, alias: str, sdir: str, edir: str, wb_id: str, dat_id: str, dev_p: Path, acc_p: Path, sch_p: Path | None = None) -> dict[str, object]:
    _, dat_id, dev, acc = tool_sdk.assert_writable(), _val_id(dat_id, _DAT_RE, "DAT"), json.loads(dev_p.read_text("utf-8")), json.loads(acc_p.read_text("utf-8"))
    dc, ac = dev.get("cases") or [], acc.get("cases") or []
    if not dc or not ac: raise ValueError("development 与 acceptance 样例均须包含非空 cases 数组")
    if not any(str(c.get("kind", "")).lower() in _NEG_KINDS for c in ac): raise ValueError("acceptance 验收集须包含至少 1 条 negative / reject 反例")
    if {_sha16_obj(c.get("input")) for c in dc} == {_sha16_obj(c.get("input")) for c in ac}: raise ValueError("development 与 acceptance 样例输入集合完全雷同，违反双套盲测原则")
    wdir, sch_info, att_extra, dfiles = tool_sdk.resolve_workbench_dir(sroot, wb_id, sdir) / dat_id, {}, "", {}
    if sch_p is not None:
        if not isinstance(sch := json.loads(sch_p.read_text("utf-8")), dict) or not sch: raise ValueError("schema.json 须为非空 JSON 对象")
        _, _, sp_out = _validate_cases_schema(sch, dc, "development"), _validate_cases_schema(sch, ac, "acceptance"), tool_sdk.atomic_write_sandbox(sroot, wdir / "schema.json", json.dumps(sch, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir)
        r_sch = sp_out.relative_to(sroot).as_posix()
        sch_info, att_extra, dfiles["contract_schema"] = {"schema_sha16": _sha16_bytes(sp_out.read_bytes()), "schema_validated": True}, f" --attach contract_schema={r_sch}", r_sch
    dp, ap = tool_sdk.atomic_write_sandbox(sroot, wdir / "development.json", json.dumps(dev, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir), tool_sdk.atomic_write_sandbox(sroot, wdir / "acceptance.json", json.dumps(acc, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir)
    r_dev, r_acc = dp.relative_to(sroot).as_posix(), ap.relative_to(sroot).as_posix()
    dfiles.update({"dev_fixture": r_dev, "acc_fixture": r_acc})
    return {"dat_id": dat_id, "dev_sha16": _sha16_bytes(dp.read_bytes()), "acc_sha16": _sha16_bytes(ap.read_bytes()), **sch_info, "dev_count": len(dc), "acc_count": len(ac), "draft_files": dfiles, "next_put_command": f"./gewu.command {alias} put --scope \"{scope}\" --id {dat_id}{att_extra} --attach dev_fixture={r_dev} --attach acc_fixture={r_acc}"}


def _load_dat_fixture(sroot: Path, sdir: str, dat_id: str, role: str) -> tuple[dict[str, object], str]:
    froot = tool_sdk.within_fence(sroot, sroot / sdir / "fixtures" / dat_id)
    direct_p, idx_p = froot / f"{role}.json", froot / "index.json"
    if direct_p.is_file() and not direct_p.is_symlink(): return json.loads(direct_p.read_text("utf-8")), _sha16_bytes((froot / "development.json" if (froot / "development.json").is_file() else direct_p).read_bytes())
    if idx_p.is_file() and not idx_p.is_symlink(): return json.loads((froot / (rev := str(json.loads(idx_p.read_text("utf-8")).get("latest") or "")) / f"{role}.json").read_text("utf-8")), rev
    raise ValueError(f"未找到 {dat_id} 已挂载的 {role}.json 伴生样例")


def _load_dat_schema(sroot: Path, sdir: str, dat_id: str) -> tuple[dict[str, object] | None, str]:
    sp = tool_sdk.within_fence(sroot, sroot / sdir / "fixtures" / dat_id / "schema.json")
    return (json.loads(sp.read_text("utf-8")), _sha16_bytes(sp.read_bytes())) if (sp.is_file() and not sp.is_symlink()) else (None, "")


def _match_val(exp: object, obs: object, mode: str, ig: set[str], unord: bool, tol: float | None) -> bool:
    if isinstance(exp, bool) or isinstance(obs, bool): return type(exp) is type(obs) and exp == obs
    if tol is not None and isinstance(exp, (int, float)) and isinstance(obs, (int, float)): return abs(float(exp) - float(obs)) <= tol
    if isinstance(exp, dict) and isinstance(obs, dict):
        ek, ok = {k for k in exp if k not in ig}, {k for k in obs if k not in ig}
        return (ek <= ok if mode == "subset" else ek == ok) and all(_match_val(exp[k], obs[k], mode, ig, unord, tol) for k in ek)
    if isinstance(exp, list) and isinstance(obs, list):
        if len(exp) != len(obs): return False
        if not unord: return all(_match_val(x, y, mode, ig, unord, tol) for x, y in zip(exp, obs))
        used: set[int] = set()
        for x in exp:
            if (hit := next((j for j, y in enumerate(obs) if j not in used and _match_val(x, y, mode, ig, unord, tol)), -1)) < 0: return False
            used.add(hit)
        return True
    return type(exp) is type(obs) and exp == obs


def _compare(expected_cases: list[dict[str, object]], obs_map: dict[str, object], exp_schema: dict[str, object] | None = None) -> dict[str, object]:
    passed, failed, sub_sch = [], [], _expected_subschema(exp_schema)
    for c in expected_cases:
        cid, exp, mcfg = str(c.get("id") or ""), c.get("expected"), (c.get("match") if isinstance(c.get("match"), dict) else {})
        mode, ig, unord, tol = str(mcfg.get("mode") or "exact").strip().lower(), {str(x) for x in (mcfg.get("ignore_keys") or []) if str(x)}, bool(mcfg.get("unordered_arrays", False)), (float(mcfg["numeric_tolerance"]) if mcfg.get("numeric_tolerance") is not None else None)
        if cid not in obs_map: failed.append({"id": cid, "reason": "missing_observed"})
        elif sub_sch is not None and mcfg.get("schema_check", True) is not False and (se := _check_schema(sub_sch, obs_map[cid], "$")): failed.append({"id": cid, "reason": "schema_violation", "details": se[:3]})
        elif not _match_val(exp, obs_map[cid], mode, ig, unord, tol): failed.append({"id": cid, "reason": "value_or_type_mismatch", "match_mode": mode})
        else: passed.append(cid)
    return {"passed": not failed, "matched": len(passed), "total": len(expected_cases), "failures": failed}


def _parse_fm(raw: str) -> dict[str, object]:
    return tool_sdk.parse_card_frontmatter(raw)[0]


def _scan_active_cards(sroot: Path, sdir: str, edir: str) -> dict[str, dict[str, object]]:
    skip_top = {sdir.split("/")[0], edir.split("/")[0], "00-index", "G01-dropzone", "00-dropzone", "05-dropzone", "M02-workbench", "60-workbench", "_shadows", "_rehearsals"}
    return {str(m["id"]): m for p in sorted(sroot.rglob("*.md")) if p.is_file() and not p.is_symlink() and p.relative_to(sroot).parts[0] not in skip_top and not (set(p.relative_to(sroot).parts) & SKIP_SEG) for m in [_parse_fm(p.read_text("utf-8-sig", errors="ignore"))] if m.get("id") and str(m.get("status") or "") not in COLD_STS}


def cmd_export_inputs(sroot: Path, sdir: str, edir: str, wb_id: str, spec_id: str, dat_id: str) -> dict[str, object]:
    tool_sdk.assert_writable()
    if bool(spec_id) == bool(dat_id): raise ValueError("export-inputs 请二选一传 --spec <SPEC-xxxx> 或 --id <DAT-xxxx>")
    if dat_id: dats, tgt = [_val_id(dat_id, _DAT_RE, "DAT")], dat_id
    else:
        tgt, cards = _val_id(spec_id, _SPEC_RE, "SPEC"), _scan_active_cards(sroot, sdir, edir)
        if not (sm := cards.get(tgt)) or sm.get("object_type") != "spec": raise ValueError(f"未找到活跃 SPEC '{tgt}'")
        mems = {str(x).split("#", 1)[0] for x in (sm.get("member_ids") or [])} | {cid for cid, cm in cards.items() if any(str(u).split("#", 1)[0] == tgt for u in (cm.get("upstream_ids") or []))}
        dats = sorted(cid for cid in mems if cid in cards and cards[cid].get("object_type") == "data_rule")
    items = {did: {"dat_id": did, "revision": rev, "case_count": len(mc), "cases": mc} for did in dats for fx, rev in [_load_dat_fixture(sroot, sdir, did, "acceptance")] for mc in [[{"id": str(c.get("id") or ""), "kind": str(c.get("kind") or "case"), "input": c.get("input")} for c in (fx.get("cases") or [])]]}
    payload = {"schema": "gewu.acceptance-inputs/v1", "target_id": tgt, "masked": True, "expected_answers_excluded": True, "dat_count": len(items), "fixtures": items}
    out_p = tool_sdk.atomic_write_sandbox(sroot, (tool_sdk.resolve_workbench_dir(sroot, wb_id, sdir) if wb_id else tool_sdk.resolve_exports_dir(sroot, "", edir)) / f"{tgt}-acceptance-inputs.json", json.dumps(payload, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir)
    return {**payload, "inputs_file": out_p.relative_to(sroot).as_posix()}


def cmd_acceptance_verify(sroot: Path, scope: str, alias: str, sdir: str, edir: str, wb_id: str, spec_id: str, observed_json: str, actor: str, verify_note: str, ws: Path | None = None) -> dict[str, object]:
    _, _, spec_id, wdir, cards = _guard_hidden_acceptance(ws, actor), tool_sdk.assert_writable(), _val_id(spec_id, _SPEC_RE, "SPEC"), tool_sdk.resolve_workbench_dir(sroot, wb_id, sdir), _scan_active_cards(sroot, sdir, edir)
    sm, errors, results, fx_revs, sch_revs, proto_shas, drift = cards.get(spec_id), [], {}, {}, {}, {}, False
    mems = ({str(x).split("#", 1)[0] for x in (sm.get("member_ids") or [])} | {cid for cid, cm in cards.items() if any(str(u).split("#", 1)[0] == spec_id for u in (cm.get("upstream_ids") or []))}) if sm else set()
    req_ids = sorted(({str(x).split("#", 1)[0] for x in ((sm or {}).get("requirement_ids") or []) if str(x).split("#", 1)[0] in cards} | {cid for cid in mems if cid in cards and cards[cid].get("object_type") == "requirement"})) if sm else []
    req_dats, pts = sorted(cid for cid in mems if cid in cards and cards[cid].get("object_type") == "data_rule"), [cards[cid] for cid in sorted(mems) if cid in cards and cards[cid].get("object_type") == "prototype"]
    try: mapping = json.loads(observed_json)
    except json.JSONDecodeError as exc: mapping, _ = None, errors.append(f"observed JSON 非法：{exc.msg}")
    no_dat_rsn, is_no_dat = (rsn := str((sm or {}).get("no_dat_reason") or "").strip()), bool(sm is not None and not req_dats and len(rsn) >= 4)
    if sm is None or sm.get("object_type") != "spec": errors.append(f"未找到活跃 SPEC '{spec_id}'")
    elif is_no_dat:
        if not isinstance(mapping, dict) or mapping: errors.append("无 DAT 规格包验收时 observed 须传 '{}'")
        if len(verify_note.strip()) < 4: errors.append("无 DAT 规格包验收须提供不少于 4 字的 --verify-note")
        for pt in pts:
            pid, ep, hp = str(pt["id"]), (ep_s := str(pt.get("entry_html") or "").strip() or f"G12-prototype/{pt['id']}/prototype.html"), tool_sdk.within_fence(sroot, sroot / ep_s)
            if not hp.is_file(): drift, _ = True, errors.append(f"原型 HTML 不存在：{ep}")
            else: proto_shas[pid] = _sha16_bytes(hp.read_bytes())
    elif not isinstance(mapping, dict) or not mapping or not req_dats: errors.append("observed 须覆盖全部关联 DAT 规则卡")
    else:
        if miss := [d for d in req_dats if d not in mapping]: errors.append(f"observed 漏测 DAT：{', '.join(miss)}")
        if extra := [d for d in sorted(mapping) if d not in req_dats]: errors.append(f"observed 含非本包 DAT：{', '.join(extra)}")
        for dat_id, obs_rel in sorted(mapping.items()):
            _, op = _val_id(dat_id, _DAT_RE, "DAT"), tool_sdk.within_fence(sroot, Path(obs_rel) if Path(str(obs_rel)).is_absolute() else (sroot / str(obs_rel)))
            if not op.is_file(): drift, _ = True, errors.append(f"观察结果不存在：{obs_rel}")
            else:
                (fx, rev), (sch_obj, sch_sha), obs = _load_dat_fixture(sroot, sdir, dat_id, "acceptance"), _load_dat_schema(sroot, sdir, dat_id), json.loads(op.read_text("utf-8"))
                cmp = _compare(fx.get("cases") or [], obs.get("results") if isinstance(obs, dict) and isinstance(obs.get("results"), dict) else obs, sch_obj)
                results[dat_id], fx_revs[dat_id] = {"dat_id": dat_id, "revision": rev, **({"schema_sha16": sch_sha} if sch_sha else {}), **cmp}, rev
                if sch_sha: sch_revs[dat_id] = sch_sha
                if not cmp["passed"] or cmp["total"] <= 0: drift = True
    failed, receipt_files, next_cmds = bool(errors or drift or (not results and not is_no_dat)), {}, []
    base_rcpt = {"schema": "gewu.acceptance-verify/v2", "mode": "no_dat" if is_no_dat else "dat_fixture", "spec_id": spec_id, "requirement_ids": req_ids, "required_dat_ids": req_dats, "fixture_revisions": fx_revs, **({"contract_schema_shas": sch_revs} if sch_revs else {}), **({"no_dat_reason": no_dat_rsn, "verify_note": verify_note.strip(), "prototype_hashes": proto_shas} if is_no_dat else {}), "verdict": "fail" if failed else "pass", "drift_detected": failed, "errors": errors, "verified_by": actor or "Verifier", "verified_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "results": results}
    for rid in (req_ids or [spec_id]):
        rel_r = receipt_files[rid] = tool_sdk.atomic_write_sandbox(sroot, wdir / f"{rid}-receipt.json", json.dumps({**base_rcpt, "req_id": rid}, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir).relative_to(sroot).as_posix()
        if not failed and rid.startswith("REQ-"): next_cmds.append(f"./gewu.command {alias} put --scope \"{scope}\" --id {rid} --attach acceptance_receipt={rel_r}")
    return {**base_rcpt, "receipt_files": receipt_files, "next_put_commands": next_cmds}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Stateless DAT dual-set fixture & JSON Schema validator, masked inputs exporter & blind acceptance receipt drafter")
    sub = ap.add_subparsers(dest="cmd", required=True)
    _, pv, pc, pe, pa = sub.add_parser("template"), sub.add_parser("validate"), sub.add_parser("check"), sub.add_parser("export-inputs"), sub.add_parser("acceptance-verify")
    _ = ([pv.add_argument(k, required=(k != "--schema"), default="") for k in ("--scope", "--workbench", "--id", "--development", "--acceptance", "--schema")], [pc.add_argument(k, required=True) for k in ("--scope", "--id", "--observed")], pc.add_argument("--role", choices=["development", "acceptance"], default="acceptance"), pe.add_argument("--scope", required=True), [pe.add_argument(k, default="") for k in ("--workbench", "--spec", "--id")], [pa.add_argument(k, required=True) for k in ("--scope", "--workbench", "--spec", "--observed")], pa.add_argument("--actor", default="Verifier"), pa.add_argument("--verify-note", default=""))
    a, dom_dir = ap.parse_args(argv), Path(__file__).resolve().parents[1]
    ws_r = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or dom_dir.parent).resolve()
    try:
        if a.cmd == "template": data, ok = cmd_template(), True
        else:
            if a.cmd == "acceptance-verify" or (a.cmd == "check" and a.role == "acceptance"): _guard_hidden_acceptance(ws_r, getattr(a, "actor", ""))
            sroot, sc, alias, sdir, edir = tool_sdk.resolve_scope_root(dom_dir, a.scope)
            _f = lambda raw_p: tool_sdk.within_fence(sroot, Path(raw_p) if Path(raw_p).is_absolute() else (sroot / raw_p.lstrip("/")))
            if a.cmd == "validate": data, ok = cmd_validate(sroot, sc, alias, sdir, edir, a.workbench, a.id, _f(a.development), _f(a.acceptance), _f(a.schema) if str(a.schema).strip() else None), True
            elif a.cmd == "export-inputs": data, ok = cmd_export_inputs(sroot, sdir, edir, a.workbench, a.spec, a.id), True
            elif a.cmd == "check":
                did, op = _val_id(a.id, _DAT_RE, "DAT"), _f(a.observed)
                (fx, rev), (sch_obj, _), obs = _load_dat_fixture(sroot, sdir, did, a.role), _load_dat_schema(sroot, sdir, did), json.loads(op.read_text("utf-8"))
                data, ok = (d_c := {"dat_id": did, "revision": rev, "role": a.role, **_compare(fx.get("cases") or [], obs.get("results") if isinstance(obs, dict) and isinstance(obs.get("results"), dict) else obs, sch_obj)}), bool(d_c["passed"])
            else: data, ok = (d_a := cmd_acceptance_verify(sroot, sc, alias, sdir, edir, a.workbench, a.spec, a.observed, a.actor, a.verify_note, ws=ws_r)), (d_a["verdict"] == "pass")
        sys.stdout.write(json.dumps({"ok": ok, "data": data}, ensure_ascii=False, indent=2) + "\n")
        return 0 if ok else 2
    except Exception as exc:  # noqa: BLE001
        msg, ec = (m_s := tool_sdk.redact_paths(str(exc))), (m_s.split(":", 1)[0].strip() if (m_s.startswith("E_") and ":" in m_s) else "")
        sys.stdout.write(json.dumps({"ok": False, **({"error_code": ec} if ec else {}), "error": msg}, ensure_ascii=False) + "\n")
        return 2


if __name__ == "__main__": raise SystemExit(main())
