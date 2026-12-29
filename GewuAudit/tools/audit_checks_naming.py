#!/usr/bin/env python3
"""Pure read-only naming-clarity & anti-confusion auditor across domains, skills, tools, gates & stages."""
from __future__ import annotations
import argparse, os, re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

_SKIP = frozenset({"GewuSpace", "GewuWeb", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs", "vendor", "demo", "build", "dist", "logs", "backups", "instances", "outputs"})
_RES_AL = frozenset({"space", "pkg", "volumes", "whoami", "checkin", "admin", "acl", "identity-mode", "status", "put", "query", "search", "trash", "gate", "ops", "capabilities", "help", "all", "companion", "draft", "trial", "certify", "optimize", "publish", "upgrade-substrate", "promote-pack"})
_RES_TL = frozenset({"status", "put", "query", "search", "trash", "gate", "ops", "cli", "kernel", "runtime"})
_SYN_A = (frozenset({"trial", "diagnose", "testdrive", "walkthrough"}), frozenset({"certify", "verify", "validate"}), frozenset({"publish", "release"}), frozenset({"draft", "scaffold"}), frozenset({"audit", "inspect"}), frozenset({"export", "dump"}))
_SYN_T = (frozenset({"diag", "trial", "diagnose"}), frozenset({"certify", "verify", "validate"}))
_STG_H = ("stage", "phase", "mode", "framework", "profile", "status", "tier")
_STG_RE = re.compile(r"(?im)^#{2,4}\s+(?:Stage\s+(\d+[a-z]?)|阶段\s*([0-9一二三四五六七八九十]+[a-z]?))\s*[：:·\-—\s]+(.+?)\s*$")
_norm = lambda s: re.sub(r"[^a-z0-9]+", "", str(s or "").strip().lower())
_strip_g = lambda s: s[4:] if s.lower().startswith("gewu") and len(s) > 4 else s
_syn = lambda a, b, gs: a.lower() != b.lower() and any(a.lower() in g and b.lower() in g for g in gs)
_add = lambda out, sev, code, tgt, path, title, detail, rem: out.append({"severity": sev, "category": "naming_clarity", "code": code, "target": tgt, "path": path, "title": title, "detail": detail, "remediation": rem})
_norm_gid = lambda g: (f"{m.group(1)}{m.group(2)}{m.group(3)}" if (m := re.fullmatch(r"([A-Z]+)0*([0-9]+)(.*)", str(g or "").strip().upper())) else str(g or "").strip().upper())
_plural = lambda a, b: a != b and min(len(a), len(b)) >= 4 and (((sh := a if len(a) < len(b) else b), (lg := b if len(a) < len(b) else a)) and (lg in (f"{sh}s", f"{sh}es") or (sh.endswith("y") and lg == f"{sh[:-1]}ies")))


def _is_link(p: Path) -> bool:
    try: return p.is_symlink() or (os.name == "nt" and bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400))
    except OSError: return False


def _dlev1(a: str, b: str) -> bool:
    if a == b: return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1: return False
    if la == lb:
        d = [i for i in range(la) if a[i] != b[i]]
        return len(d) == 1 or (len(d) == 2 and d[1] == d[0] + 1 and a[d[0]] == b[d[1]] and a[d[1]] == b[d[0]])
    sh, lg = (a, b) if la < lb else (b, a); i = j = sk = 0
    while i < len(sh) and j < len(lg):
        if sh[i] == lg[j]: i += 1; j += 1
        elif sk == 0: sk = 1; j += 1
        else: return False
    return True


def _near(a: str, b: str, min_len: int = 5) -> bool:
    na, nb = _norm(a), _norm(b)
    return na == nb or _plural(na, nb) or (min(len(na), len(nb)) >= min_len and _dlev1(na, nb))


def _read_dom(dom: Path) -> Dict[str, Any]:
    raw = (dom / "DOMAIN.md").read_text("utf-8", errors="ignore").replace("\r\n", "\n") if (dom / "DOMAIN.md").is_file() else ""
    hdr = raw[4 : raw.find("\n---\n", 4)] if (raw.startswith("---\n") and "\n---\n" in raw[4:]) else ""
    body = raw[raw.find("\n---\n", 4) + 5 :] if hdr else raw
    pk = lambda k, d: (m.group(1).strip() if (m := re.search(rf'^\s*{k}\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', hdr, re.M)) else d)
    gates: List[Dict[str, str]] = []; cur: Optional[Dict[str, str]] = None
    if (gf := dom / "schema/gates.yaml").is_file() and not _is_link(gf):
        for ln in gf.read_text("utf-8", errors="ignore").splitlines():
            if m1 := re.match(r'^\s*-\s*id\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?', ln): cur = {"id": m1.group(1), "name": ""}; gates.append(cur)
            elif cur is not None and not cur["name"] and (m2 := re.match(r'^\s*name\s*:\s*["\']?([^"\'#\r\n]+)["\']?', ln)): cur["name"] = m2.group(1).strip()
    objs: Dict[str, Dict[str, Any]] = {}
    for sn in ("meta.yaml", "lifecycle.yaml"):
        if not (sf := dom / "schema" / sn).is_file() or _is_link(sf): continue
        in_o, co, in_e = False, "", False
        for ln in sf.read_text("utf-8", errors="ignore").splitlines():
            if not ln.strip() or ln.lstrip().startswith("#"): continue
            ind = len(ln) - len(ln.lstrip(" "))
            if ind == 0: in_o, co, in_e = ln.strip().startswith("objects:"), "", False; continue
            if not in_o: continue
            if ind == 2 and re.match(r"^\s{2}([a-z][a-z0-9_]*)\s*:\s*$", ln): co, in_e = ln.strip().rstrip(":"), False; objs.setdefault(co, {"prefix": "", "statuses": [], "enums": {}}); continue
            if not co: continue
            if ind == 4:
                in_e = ln.strip().startswith("enums:")
                if mp := re.match(r'^\s{4}prefix\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?', ln): objs[co]["prefix"] = mp.group(1).strip()
                elif ms := re.match(r"^\s{4}statuses\s*:\s*\[([^\]]*)\]", ln): objs[co]["statuses"] = [x.strip().strip("\"'") for x in ms.group(1).split(",") if x.strip().strip("\"'")]
            elif ind == 6 and in_e and (me := re.match(r"^\s{6}([a-z][a-z0-9_]*)\s*:\s*\[([^\]]*)\]", ln)): objs[co]["enums"][me.group(1)] = [x.strip().strip("\"'") for x in me.group(2).split(",") if x.strip().strip("\"'")]
    stages = [((m.group(1) or m.group(2) or "").strip(), re.sub(r"[（(].*?[）)]", "", m.group(3)).strip()) for m in _STG_RE.finditer(body)]
    sr = dom / "skills"
    skills = [(sd.name, (mn.group(1).strip() if (mn := re.search(r'^\s*name\s*:\s*["\']?([^\n"\'#]+?)["\']?\s*$', ((sd / "SKILL.md").read_text("utf-8", errors="ignore")[:400] if (sd / "SKILL.md").is_file() else ""), re.M)) else "")) for sd in (sorted(sr.iterdir()) if sr.is_dir() and not _is_link(sr) else []) if sd.is_dir() and not _is_link(sd) and not sd.name.startswith(".")]
    tools = [(sub, fp.stem) for sub in ("tools", "hooks") if (dom / sub).is_dir() and not _is_link(dom / sub) for fp in sorted((dom / sub).glob("*.py")) if fp.is_file() and not _is_link(fp) and fp.name != "__init__.py"]
    if sr.is_dir() and not _is_link(sr): tools.extend((f"skills/{sc.parents[1].name}/scripts", sc.stem) for sc in sorted(sr.glob("*/scripts/*.py")) if sc.is_file() and not _is_link(sc) and sc.name != "__init__.py")
    return {"domain_id": pk("domain_id", dom.name), "cli_alias": pk("cli_alias", dom.name.lower()), "dir": dom.name, "gates": gates, "objects": objs, "stages": stages, "skills": skills, "tools": tools}


def _check_domain(out: List[Dict[str, Any]], m: Mapping[str, Any], pack_ids: Set[str]) -> None:
    did, al, pfx = str(m["domain_id"]), str(m["cli_alias"]).lower(), f"{m['dir']}/"
    if al in _RES_AL: _add(out, "P0", "AUD_NAMING_DOMAIN_RESERVED_ALIAS", did, f"{pfx}DOMAIN.md", f"域别名 '{al}' 占用系统保留词", "与网关或内核命令路由冲突。", "更换独有短别名。")
    if al in pack_ids: _add(out, "P1", "AUD_NAMING_DOMAIN_PACK_COLLISION", did, f"{pfx}DOMAIN.md", f"域别名 '{al}' 与共享包 packs/{al} 重名", "易导致域与共享技能包混淆。", "保持域别名与 packs/ 互斥。")
    sk_rows: List[Tuple[str, str]] = []
    for fld, fmn in m["skills"]:
        if fmn and fmn != fld: _add(out, "P1", "AUD_NAMING_SKILL_MISMATCH", did, f"{pfx}skills/{fld}/SKILL.md", f"技能目录 '{fld}' 与 name '{fmn}' 不一致", "目录名与声明偏离。", "统一两者名称。")
        if not fld.startswith(f"{al}-"): _add(out, "P1", "AUD_NAMING_SKILL_PREFIX_MISSING", did, f"{pfx}skills/{fld}/SKILL.md", f"技能 '{fld}' 缺少域前缀 '{al}-'", "易在全局技能池冲突。", f"重命名为 '{al}-<动词>'。"); suf = fld
        else:
            suf = fld[len(al) + 1 :]
            if suf.lower() == al: _add(out, "P1", "AUD_NAMING_SKILL_TAUTOLOGY", did, f"{pfx}skills/{fld}/SKILL.md", f"技能名 '{fld}' 叠词重复域别名", "易混淆主命令与子技能。", f"改用明确后缀（如 '{al}-walkthrough'）。")
        if fld in pack_ids: _add(out, "P0", "AUD_NAMING_SKILL_PACK_COLLISION", did, f"{pfx}skills/{fld}/SKILL.md", f"域技能 '{fld}' 与共享包同名", "会在 .agents/skills/ 覆盖冲突。", f"改为 '{al}-{fld}'。")
        sk_rows.append((fld, suf))
    for i, (f1, s1) in enumerate(sk_rows):
        for f2, s2 in sk_rows[i + 1 :]:
            if _near(s1, s2, 4) or _syn(s1, s2, _SYN_A): _add(out, "P1", "AUD_NAMING_SKILL_CONFUSABLE", did, f"{pfx}skills/{f1}/SKILL.md", f"域内技能名相近混淆：'{f1}' 与 '{f2}'", f"后缀 '{s1}' 与 '{s2}' 拼写近似或属近义动词。", "合并或改用互斥动词后缀。")
    tls: List[Tuple[str, str]] = list(m["tools"])
    for sub, st in tls:
        if st.lower() in _RES_TL: _add(out, "P1", "AUD_NAMING_TOOL_RESERVED_CMD", did, f"{pfx}{sub}/{st}.py", f"工具 '{sub}/{st}.py' 与内核命令重名", "易混淆盒内命令与盒外脚本。", "改用业务语境脚本名。")
        elif st.lower() == al: _add(out, "P2", "AUD_NAMING_TOOL_ALIAS_COLLISION", did, f"{pfx}{sub}/{st}.py", f"工具 '{sub}/{st}.py' 与域别名重名", "易与域 CLI 命令混淆。", "改为动作+对象脚本名。")
    for i, (sb1, st1) in enumerate(tls):
        p1 = st1.split("_", 1)
        for sb2, st2 in tls[i + 1 :]:
            p2 = st2.split("_", 1)
            if _near(st1, st2, 5) or (len(p1) == 2 and len(p2) == 2 and p1[1] == p2[1] and _syn(p1[0], p2[0], _SYN_T)): _add(out, "P1", "AUD_NAMING_TOOL_CONFUSABLE", did, f"{pfx}{sb1}/{st1}.py", f"工具/探针名相近混淆：'{st1}.py' 与 '{st2}.py'", f"'{sb1}/{st1}.py' 与 '{sb2}/{st2}.py' 重名或近义混淆。", "保留唯一标准工具名。")
    gates, objs = list(m["gates"]), dict(m["objects"]); pfx_map = {str(v.get("prefix") or "").upper(): k for k, v in objs.items() if v.get("prefix")}; gseen: Dict[str, str] = {}
    for g in gates:
        gid, ng = g["id"], _norm_gid(g["id"])
        if ng in gseen: _add(out, "P0", "AUD_NAMING_GATE_ID_COLLISION", did, f"{pfx}schema/gates.yaml", f"门禁编号冲突：'{gseen[ng]}' 与 '{gid}'", f"归一化同为 '{ng}'。", "分配唯一连续门禁编号。")
        gseen[ng] = gid
        if gid.upper() in pfx_map: _add(out, "P1", "AUD_NAMING_GATE_PREFIX_COLLISION", did, f"{pfx}schema/gates.yaml", f"门禁 '{gid}' 与对象前缀重名", f"与对象 '{pfx_map[gid.upper()]}' 前缀冲突。", "门禁统一用 G1..Gn。")
    for i, g1d in enumerate(gates):
        g1, nm1 = g1d["id"], re.sub(r"[（(].*?[）)]", "", g1d["name"]).strip()
        for g2d in gates[i + 1 :]:
            g2, nm2 = g2d["id"], re.sub(r"[（(].*?[）)]", "", g2d["name"]).strip()
            if nm1 and nm2 and (nm1 == nm2 or (min(len(nm1), len(nm2)) >= 4 and (nm1 in nm2 or nm2 in nm1)) or SequenceMatcher(None, nm1, nm2).ratio() >= 0.80): _add(out, "P1", "AUD_NAMING_GATE_NAME_CONFUSABLE", did, f"{pfx}schema/gates.yaml", f"门禁名称相近混淆：{g1} 与 {g2}", f"'{g1d['name']}' 与 '{g2d['name']}' 高度雷同。", "用各阶段独特产出与动作区分。")
    stgs: List[Tuple[str, str]] = list(m["stages"])
    for i, (n1, t1) in enumerate(stgs):
        for n2, t2 in stgs[i + 1 :]:
            if (n1.lower() == n2.lower() and t1 != t2) or (n1.lower() != n2.lower() and (t1 == t2 or SequenceMatcher(None, t1, t2).ratio() >= 0.80)): _add(out, "P1", "AUD_NAMING_STAGE_CONFUSABLE", did, f"{pfx}DOMAIN.md", f"阶段标题冲突或雷同：Stage {n1} 与 Stage {n2}", f"'{t1}' 与 '{t2}' 易混淆。", "区分各阶段标题与编号。")
    gset, oitems = {g["id"].upper() for g in gates}, sorted(objs.items())
    for i, (o1, v1) in enumerate(oitems):
        for o2, v2 in oitems[i + 1 :]:
            if v1.get("prefix") and v1.get("prefix") == v2.get("prefix"): _add(out, "P0", "AUD_NAMING_OBJECT_PREFIX_COLLISION", did, f"{pfx}schema/meta.yaml", f"对象前缀冲突：'{o1}' 与 '{o2}'", f"共用前缀 '{v1['prefix']}'。", "为每类对象分配唯一前缀。")
            if _near(o1, o2, 5): _add(out, "P1", "AUD_NAMING_OBJECT_CONFUSABLE", did, f"{pfx}schema/meta.yaml", f"对象类型名相近混淆：'{o1}' 与 '{o2}'", "拼写近似或单复数混淆。", "使用清晰区分的对象名。")
        for lbl, vals in ([("statuses", v1.get("statuses") or [])] + [(f"enums.{ek}", ev) for ek, ev in (v1.get("enums") or {}).items() if any(h in ek.lower() for h in _STG_H)]):
            for v in vals:
                if v.upper() in gset: _add(out, "P1", "AUD_NAMING_STAGE_GATE_COLLISION", did, f"{pfx}schema/meta.yaml", f"阶段/状态 '{v}' 与门禁重名（{o1}.{lbl}）", "跨命名空间碰撞。", "改用语义阶段词。")
            for k1, a1 in enumerate(vals):
                for a2 in vals[k1 + 1 :]:
                    if _near(a1, a2, 5) or _syn(a1, a2, _SYN_A): _add(out, "P1", "AUD_NAMING_STAGE_ENUM_CONFUSABLE", did, f"{pfx}schema/meta.yaml", f"阶段/状态枚举混淆（{o1}.{lbl}）：'{a1}' 与 '{a2}'", "存在重复、编辑距离 <= 1 或近义词碰撞。", "统一为语义互斥的枚举值。")


def run_naming_clarity_checks(ws: Path, target: str = "all") -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    doms = [_read_dom(ch) for ch in sorted(ws.iterdir()) if ch.is_dir() and not ch.name.startswith(".") and ch.name not in _SKIP and not _is_link(ch) and (ch / "DOMAIN.md").is_file() and not _is_link(ch / "DOMAIN.md")]
    packs = {pd.name.lower() for pd in sorted((ws / "packs").iterdir()) if pd.is_dir() and not pd.name.startswith(".")} if (ws / "packs").is_dir() and not _is_link(ws / "packs") else set()
    tlo = str(target or "all").strip().casefold()
    for m in doms:
        if tlo in ("all", "gewuspace") or str(m["domain_id"]).casefold() == tlo: _check_domain(out, m, packs)
    for i, m1 in enumerate(doms):
        d1, a1 = str(m1["domain_id"]), str(m1["cli_alias"])
        for m2 in doms[i + 1 :]:
            d2, a2 = str(m2["domain_id"]), str(m2["cli_alias"])
            if tlo not in ("all", "gewuspace") and d1.casefold() != tlo and d2.casefold() != tlo: continue
            tgt = d1 if (tlo in ("all", "gewuspace") or d1.casefold() == tlo) else d2
            if d1.casefold() == d2.casefold() or a1.casefold() == a2.casefold(): _add(out, "P0", "AUD_NAMING_DOMAIN_DUPLICATE", tgt, f"{tgt}/DOMAIN.md", f"域名或别名冲突：'{d1}'({a1}) 与 '{d2}'({a2})", "两域使用了相同 domain_id 或 cli_alias。", "分配全局唯一域名与别名。")
            elif _near(_strip_g(d1), _strip_g(d2), 4) or _near(a1, a2, 4) or _syn(a1, a2, _SYN_A): _add(out, "P1", "AUD_NAMING_DOMAIN_CONFUSABLE", tgt, f"{tgt}/DOMAIN.md", f"域名或别名相近混淆：'{d1}'({a1}) 与 '{d2}'({a2})", "核心词编辑距离 <= 1、仅差单复数或近义冲突。", "改用辨识度更高的域名与别名。")
    sk_own: Dict[str, List[str]] = {}
    for m in doms:
        for fld, _ in m["skills"]: sk_own.setdefault(fld.lower(), []).append(str(m["domain_id"]))
    for sk, own in sorted(sk_own.items()):
        if len(own) > 1 and (tlo in ("all", "gewuspace") or any(x.casefold() == tlo for x in own)): _add(out, "P0", "AUD_NAMING_SKILL_COLLISION", own[0], f"{own[0]}/skills/{sk}/SKILL.md", f"跨域技能名冲突：'{sk}'", f"同时存在于 {', '.join(own)}。", "各域技能须使用独立 <cli_alias>- 前缀。")
    if tlo in ("all", "gewuspace"):
        ps = sorted(packs)
        for i, p1 in enumerate(ps):
            for p2 in ps[i + 1 :]:
                if _near(p1, p2, 5): _add(out, "P1", "AUD_NAMING_PACK_CONFUSABLE", f"packs/{p1}", f"packs/{p1}/PACK.yaml", f"共享技能包名相近混淆：'{p1}' 与 '{p2}'", "两共享包命名近似，易致误选。", "合并或提升 pack_id 辨识度。")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Pure read-only naming-clarity & anti-confusion auditor for GewuAudit."); ap.parse_args()
