#!/usr/bin/env python3
"""Design tokens derivation, DAT contract schemas/error-codes collector, baseline_pack release diff & README-HANDOFF builder."""
from __future__ import annotations
import argparse, hashlib, json, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path: sys.path.insert(0, str(_HERE))
for _d in (_HERE.parents[1], _HERE.parents[2] / "tool-catalog", _HERE.parents[2] / "tools"):
    if (_d / "tool_sdk.py").is_file() and str(_d) not in sys.path: sys.path.insert(0, str(_d))
import tool_sdk

_HEX_RE, _PX_RE, _SLUG_RE = re.compile(r"#[0-9A-Fa-f]{6}\b"), re.compile(r"^\d+(?:\.\d+)?px$"), re.compile(r"[^a-z0-9-]+")
_sha16 = lambda b: hashlib.sha256(b).hexdigest()[:16]
_as_list = lambda v: [str(x).strip() for x in v if str(x).strip()] if isinstance(v, list) else [x.strip() for x in str(v or "").split(",") if x.strip()]
_tok_key = lambda s: _SLUG_RE.sub("-", s.strip().strip("`*'\"").lower()).strip("-")


def _parse_md_card(raw: str) -> Tuple[Dict[str, Any], str]:
    txt = raw.replace("\r\n", "\n")
    if not txt.startswith("---\n") or "\n---\n" not in txt[4:]: return {}, txt.strip()
    ei, meta, ck = txt.find("\n---\n", 4), {}, ""
    for ln in txt[4:ei].splitlines():
        st = ln.strip()
        if not st or st.startswith("#"): continue
        if ck and ln.startswith("  - "): meta.setdefault(ck, []).append(st[2:].strip().strip("\"'"))
        elif ":" in st:
            k, v = (x.strip() for x in st.split(":", 1))
            meta[k], ck = ([], k) if not v else (([x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip().strip("\"'")], "") if (v.startswith("[") and v.endswith("]")) else (v.strip("\"'"), ""))
        else: ck = ""
    return meta, txt[ei + 5 :].split("<!-- gewu:auto:start -->", 1)[0].strip()


def resolve_theme_dir(sroot: Path, thm: Dict[str, Any]) -> Path:
    cid = str(thm["id"]).strip()
    cands: List[Path] = []
    rel_s = str(thm.get("rel") or "").strip()
    if rel_s:
        parent_s = Path(rel_s).parent.as_posix()
        if parent_s and parent_s != ".":
            cands.append(sroot / parent_s / cid)
    for rel_c in (Path("G09-components") / cid, Path("30-elements") / "themes" / cid):
        p = sroot / rel_c
        if p not in cands:
            cands.append(p)
    for p in cands:
        fp = tool_sdk.within_fence(sroot, p)
        if fp.is_dir() and not fp.is_symlink():
            return fp
    return tool_sdk.within_fence(sroot, cands[0])


def derive_theme_tokens(sroot: Path, thm: Dict[str, Any]) -> Dict[str, Any]:
    cid, fam = thm["id"], str(thm["meta"].get("style_family") or "enterprise_light")
    tdir, d_rel = resolve_theme_dir(sroot, thm), str(thm["meta"].get("design_md") or "").strip()
    dp = tool_sdk.within_fence(sroot, sroot / d_rel) if d_rel else (tdir / "DESIGN.md")
    d_txt = dp.read_text("utf-8") if (dp.is_file() and not dp.is_symlink()) else thm["body"]
    colors, typo = {}, {}
    for ln in d_txt.splitlines():
        if "|" not in ln or ln.lstrip().startswith("| :---") or "---" in ln.replace(" ", ""): continue
        cells = [c.strip().strip("`") for c in ln.strip().strip("|").split("|")]
        if len(cells) >= 2 and (hm := _HEX_RE.search(cells[1])) and (rk := _tok_key(cells[0])): colors[rk] = hm.group(0).upper()
        elif len(cells) >= 4 and _PX_RE.match(cells[1]) and (tk := _tok_key(cells[0])): typo[tk] = {"size": cells[1], "weight": cells[2], "line_height": cells[3]}
    tj_p = tdir / "tokens.json"
    if tj_p.is_file() and not tj_p.is_symlink():
        att_j = json.loads(tj_p.read_text("utf-8"))
        if isinstance(att_j.get("colors"), dict): colors.update({str(k): str(v) for k, v in att_j["colors"].items()})
        if isinstance(att_j.get("typography"), dict): typo.update(att_j["typography"])
    tf_rel = str(thm["meta"].get("tokens_file") or "").strip()
    tc_p = tool_sdk.within_fence(sroot, sroot / tf_rel) if tf_rel else (tdir / "tokens.css")
    if tc_p.is_file() and not tc_p.is_symlink(): css_txt, src = tc_p.read_text("utf-8"), "attached"
    else:
        src = "derived_from_design_md"
        v_lines = [*(f"  --color-{k}: {v};" for k, v in colors.items()), *(f"  --font-{k}-{p.replace('_', '-')}: {pv};" for k, tv in typo.items() for p, pv in tv.items() if pv)]
        css_txt = f"/* Design Tokens ({cid} · {fam} · {src}) */\n:root {{\n" + "\n".join(v_lines) + "\n}\n"
    tok_obj = {"schema": "gewu.design-tokens/v1", "theme_id": cid, "style_family": fam, "source": src, "colors": colors, "typography": typo}
    return {"theme_id": cid, "source": src, "css_sha16": _sha16(css_txt.encode("utf-8")), "color_count": len(colors), "typography_count": len(typo), "tokens_css": css_txt, "tokens_json": tok_obj}


def _schema_props(sch: Any) -> Tuple[Set[str], Set[str]]:
    if not isinstance(sch, dict): return set(), set()
    props, reqs = set(), set()
    for pfx, sub in (("", sch), ("input.", sch.get("input")), ("expected.", sch.get("expected"))):
        if isinstance(sub, dict) and isinstance(sub.get("properties"), dict):
            props.update(f"{pfx}{k}" for k in sub["properties"]); reqs.update(f"{pfx}{k}" for k in (sub.get("required") or []))
    return props, reqs


def collect_dat_contracts(sroot: Path, sdir: str, picked: Dict[str, Dict[str, Any]], dev_fixtures: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    schemas, errs, seen_e = {}, [], set()
    for cid, c in sorted(picked.items()):
        if c["type"] != "data_rule": continue
        sp = tool_sdk.within_fence(sroot, sroot / sdir / "fixtures" / cid / "schema.json")
        if sp.is_file() and not sp.is_symlink():
            sobj = json.loads(sp.read_text("utf-8")); schemas[cid] = {"sha256": _sha16(sp.read_bytes()), "path": sp.relative_to(sroot).as_posix(), "schema": sobj}
            for ec in (sobj.get("error_codes") or []):
                if isinstance(ec, dict) and ec.get("code") and (cid, str(ec["code"])) not in seen_e: seen_e.add((cid, str(ec["code"]))); errs.append({"dat_id": cid, **ec})
        for cs in (((dev_fixtures.get(cid) or {}).get("development") or {}).get("cases") or []):
            exp = cs.get("expected") if isinstance(cs.get("expected"), dict) else {}
            code = str(exp.get("error_code") or exp.get("error") or exp.get("code") or "").strip()
            if code and (cid, code) not in seen_e: seen_e.add((cid, code)); errs.append({"dat_id": cid, "code": code, "case_id": str(cs.get("id") or ""), "message": str(exp.get("message") or "")})
    return schemas, {"schema": "gewu.error-codes/v1", "count": len(errs), "errors": errs}


def _resolve_baseline_dir(sroot: Path, pkg: Dict[str, Any], cur_dig: str) -> Optional[Path]:
    raw = str(pkg["meta"].get("baseline_pack") or "").strip()
    if not raw: return None
    sroot_specs = sroot / Path(pkg["rel"]).parts[0]
    if ":" in raw:
        bspec, bdig = (x.strip() for x in raw.split(":", 1)); cand = tool_sdk.within_fence(sroot, sroot_specs / bspec / "release" / bdig)
        return cand if (cand / "manifest.json").is_file() else None
    if raw.startswith("SPEC-"):
        rroot = tool_sdk.within_fence(sroot, sroot_specs / raw / "release")
        mfs = [p.parent for p in (sorted(rroot.glob("*/manifest.json")) if rroot.is_dir() else ()) if p.parent.name != cur_dig]
        return mfs[-1] if mfs else None
    own = tool_sdk.within_fence(sroot, sroot_specs / pkg["id"] / "release" / raw)
    if (own / "manifest.json").is_file(): return own
    hits = sorted(sroot_specs.glob(f"*/release/{raw}/manifest.json")) if sroot_specs.is_dir() else []
    return tool_sdk.within_fence(sroot, hits[0].parent) if hits else None


def build_baseline_diff(sroot: Path, pkg: Dict[str, Any], cur_dig: str, picked: Dict[str, Dict[str, Any]], schemas: Dict[str, Any], dev_fixtures: Dict[str, Any], sdir: str = "S10-system") -> Optional[Dict[str, Any]]:
    raw_base, bdir = str(pkg["meta"].get("baseline_pack") or "").strip(), _resolve_baseline_dir(sroot, pkg, cur_dig)
    if not raw_base or bdir is None: return None
    bmf = json.loads((bdir / "manifest.json").read_text("utf-8")); bdig, bpkg = str(bmf.get("pack_digest") or bdir.name), str(bmf.get("package_id") or pkg["id"])
    bcards = {cid: {"id": cid, "type": str(fm.get("object_type") or ""), "title": str(fm.get("title") or cid), "meta": fm, "body_sha16": _sha16((bd + "\n").encode("utf-8"))} for mp in sorted(bdir.glob("*.md")) for fm, bd in [_parse_md_card(mp.read_text("utf-8-sig", errors="replace"))] for cid in [str(fm.get("id") or mp.stem).strip()] if cid}
    track_t = {"requirement", "page", "data_rule", "component", "theme", "prototype"}
    cur_m, old_m = {k: v for k, v in picked.items() if v["type"] in track_t}, {k: v for k, v in bcards.items() if v["type"] in track_t}
    added = [{"id": k, "type": cur_m[k]["type"], "title": cur_m[k]["title"], "change_kind": str(cur_m[k]["meta"].get("change_kind") or "new")} for k in sorted(set(cur_m) - set(old_m))]
    removed = [{"id": k, "type": old_m[k]["type"], "title": old_m[k]["title"]} for k in sorted(set(old_m) - set(cur_m))]
    modified = [{"id": k, "type": cur_m[k]["type"], "title": cur_m[k]["title"], "change_kind": str(cur_m[k]["meta"].get("change_kind") or "modify")} for k in sorted(set(cur_m) & set(old_m)) if str(cur_m[k]["meta"].get("body_sha256") or "") != str(old_m[k]["meta"].get("body_sha256") or old_m[k]["body_sha16"]) or cur_m[k]["title"] != old_m[k]["title"] or _as_list(cur_m[k]["meta"].get("anchors")) != _as_list(old_m[k]["meta"].get("anchors")) or _as_list(cur_m[k]["meta"].get("roles")) != _as_list(old_m[k]["meta"].get("roles")) or str(cur_m[k]["meta"].get("contract_schema_sha256") or "") != str(old_m[k]["meta"].get("contract_schema_sha256") or "") or str(cur_m[k]["meta"].get("fixture_revision") or "") != str(old_m[k]["meta"].get("fixture_revision") or "")]
    pg_diffs, dat_diffs = [], []
    for k in sorted({x["id"] for x in [*added, *modified, *removed]}):
        nc, oc = cur_m.get(k), old_m.get(k)
        if (nc or oc or {}).get("type") == "page":
            na, oa = {a.split("|", 1)[0].strip().lstrip("#") for a in _as_list((nc or {}).get("meta", {}).get("anchors"))}, {a.split("|", 1)[0].strip().lstrip("#") for a in _as_list((oc or {}).get("meta", {}).get("anchors"))}
            nr, orl, nrt, ort = set(_as_list((nc or {}).get("meta", {}).get("roles"))), set(_as_list((oc or {}).get("meta", {}).get("roles"))), str((nc or {}).get("meta", {}).get("route_path") or ""), str((oc or {}).get("meta", {}).get("route_path") or "")
            if na != oa or nr != orl or nrt != ort: pg_diffs.append({"page_id": k, "added_anchors": sorted(na - oa), "removed_anchors": sorted(oa - na), "added_roles": sorted(nr - orl), "removed_roles": sorted(orl - nr), "old_route": ort, "new_route": nrt})
    for k in sorted({k for k, v in cur_m.items() if v["type"] == "data_rule"} | {k for k, v in old_m.items() if v["type"] == "data_rule"}):
        nc, oc = cur_m.get(k), old_m.get(k)
        old_sp = next((p for p in (bdir / "artifacts" / sdir / "fixtures" / k / "schema.json", bdir / "artifacts/S10-system/fixtures" / k / "schema.json", bdir / "artifacts/90-system/fixtures" / k / "schema.json") if p.is_file()), bdir / "artifacts" / sdir / "fixtures" / k / "schema.json")
        np, nrq = _schema_props((schemas.get(k) or {}).get("schema")); op, orq = _schema_props(json.loads(old_sp.read_text("utf-8")) if old_sp.is_file() else None)
        n_ssha, o_ssha = str((schemas.get(k) or {}).get("sha256") or (nc or {}).get("meta", {}).get("contract_schema_sha256") or ""), (_sha16(old_sp.read_bytes()) if old_sp.is_file() else str((oc or {}).get("meta", {}).get("contract_schema_sha256") or ""))
        n_frev, o_frev = str((dev_fixtures.get(k) or {}).get("sha256") or (nc or {}).get("meta", {}).get("fixture_revision") or ""), str((oc or {}).get("meta", {}).get("fixture_revision") or "")
        if n_ssha != o_ssha or n_frev != o_frev or np != op or nrq != orq: dat_diffs.append({"dat_id": k, "old_schema_sha256": o_ssha, "new_schema_sha256": n_ssha, "added_fields": sorted(np - op), "removed_fields": sorted(op - np), "added_required": sorted(nrq - orq), "removed_required": sorted(orq - nrq), "old_fixture_revision": o_frev, "new_fixture_revision": n_frev})
    lns = [f"# {pkg['id']} · 基线增量变更记录（CHANGELOG）", "", f"- 对比基线：`{bpkg}`（`{bdig}`） -> 当前版本：`{pkg['id']}`（`{cur_dig or 'draft'}`）", f"- 卡片变更汇总：新增 `{len(added)}` 张、修订 `{len(modified)}` 张、移除/下线 `{len(removed)}` 张", ""]
    if added or modified or removed:
        lns.extend(["## 1. 卡片级变更清单", "", "| 动作 | 编号 | 类型 | 标题 |", "| :--- | :--- | :--- | :--- |", *(f"| {tag} | `{it['id']}` | `{it['type']}` | {it['title']} |" for tag, arr in (("新增", added), ("修订", modified), ("移除", removed)) for it in arr), ""])
    if pg_diffs:
        lns.extend(["## 2. 页面路由、权限角色与 DOM 锚点变更", "", "| 页面 | 路由变化 | 新增锚点 | 移除锚点 | 角色权限变化 |", "| :--- | :--- | :--- | :--- | :--- |", *(f"| `{pd['page_id']}` | `{pd['old_route'] or '-'}` -> `{pd['new_route'] or '-'}` | {', '.join(pd['added_anchors']) or '-'} | {', '.join(pd['removed_anchors']) or '-'} | +{','.join(pd['added_roles']) or '-'} / -{','.join(pd['removed_roles']) or '-'} |" for pd in pg_diffs), ""])
    if dat_diffs:
        lns.extend(["## 3. 数据契约 Schema 字段与样例版本变更", "", "| 数据卡 | Schema 摘要变化 | 新增字段 | 移除字段 | 样例版本变化 |", "| :--- | :--- | :--- | :--- | :--- |", *(f"| `{dd['dat_id']}` | `{dd['old_schema_sha256'] or '-'}` -> `{dd['new_schema_sha256'] or '-'}` | {', '.join(dd['added_fields']) or '-'} | {', '.join(dd['removed_fields']) or '-'} | `{dd['old_fixture_revision'] or '-'}` -> `{dd['new_fixture_revision'] or '-'}` |" for dd in dat_diffs), ""])
    return {"schema": "gewu.baseline-diff/v1", "baseline_ref": raw_base, "baseline_package_id": bpkg, "baseline_pack_digest": bdig, "current_pack_digest": cur_dig, "added_cards": added, "modified_cards": modified, "removed_cards": removed, "page_diffs": pg_diffs, "data_rule_diffs": dat_diffs, "changelog_md": "\n".join(lns).strip() + "\n"}


def render_readme_handoff(pkg_id: str, bundle: Dict[str, Any], matrix: Dict[str, Any], tokens_map: Dict[str, Any], schemas: Dict[str, Any], diff_obj: Optional[Dict[str, Any]]) -> str:
    lns = [f"# {pkg_id} · 研发开工交接总览（README-HANDOFF）", "", f"- 包状态：`{bundle['package_status']}`（冻结校验：`{bundle['frozen_verified']}`，基线摘要：`{bundle.get('release_pack_digest') or 'unfrozen'}`，交接包指纹：`{bundle['bundle_sha16']}`）", f"- 契约与视觉资产：路由页面 `{matrix['page_count']}` 张、可执行 JSON Schema `{len(schemas)}` 份、主题 Token `{len(tokens_map)}` 套", ""]
    if diff_obj: lns.extend([diff_obj["changelog_md"].strip(), ""])
    if matrix.get("routes"):
        lns.extend(["## 路由 × 角色 × DOM 锚点 × 数据契约全景表", "", "| 页面 | 路由 | 准入角色 | 核心 DOM 锚点 | 绑定组件/数据 |", "| :--- | :--- | :--- | :--- | :--- |", *(f"| `{r['page_id']}` {r['title']} | `{r['route']}` | {', '.join(r['roles']) or '-'} | {', '.join(r['anchors']) or '-'} | {', '.join([*r['component_ids'], *r['data_rule_ids']]) or '-'} |" for r in matrix["routes"]), ""])
    lns.extend(["## 工程非功能边界开工核对单", "", "- [ ] 权限与数据隔离：核对 `contracts/route-role-anchor-matrix.json` 页面角色守卫、按钮级动作权限与多租户行级过滤", "- [ ] 并发、幂等与错误码：核对 `contracts/schemas/*.schema.json` 与 `contracts/error-codes.json` 写操作幂等键、乐观锁及客户端重试策略", "- [ ] 视觉与前端锚点还原：直接引入 `design/tokens.css` 变量并在实装 DOM 完整保留 `data-gewu-anchor` / `#anchor`", "- [ ] 灰度、迁移与盲测自检：确认存量迁移脚本与开关回滚预案就绪，并用 `fixtures/*/acceptance-inputs.json` 跑通实测输出提交 G13b 盲测", ""])
    return "\n".join(lns)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="R&D handoff contracts, design tokens & baseline diff helper")
    ap.parse_args(argv); sys.stdout.write(json.dumps({"ok": True, "pack": "bundle-export", "helper": "handoff_contracts"}, ensure_ascii=False) + "\n"); return 0


if __name__ == "__main__": raise SystemExit(main())
