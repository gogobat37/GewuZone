#!/usr/bin/env python3
"""Naming clarity & anti-confusion linter across domains, skills, tools, gates & stages.

Enforced by GewuForge (draft / trial / certify / optimize) to prevent ambiguous or
near-identical names that mislead Agents and humans. Pure Python stdlib, read-only.
"""
from __future__ import annotations

from difflib import SequenceMatcher
from pathlib import Path
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

RESERVED_DOMAIN_ALIASES = frozenset({
    "space", "pkg", "volumes", "whoami", "checkin", "admin", "acl", "identity-mode",
    "status", "put", "query", "search", "trash", "gate", "ops", "capabilities", "describe", "tool", "help", "all",
    "companion", "draft", "trial", "certify", "optimize", "publish", "upgrade-substrate", "promote-pack",
    "compile", "check", "trace-export",
})
RESERVED_TOOL_STEMS = frozenset({
    "status", "put", "query", "search", "trash", "gate", "ops", "describe", "tool", "cli", "kernel", "runtime",
})
SYNONYM_ACTION_GROUPS: Tuple[frozenset[str], ...] = (
    frozenset({"trial", "diagnose", "testdrive", "walkthrough"}),
    frozenset({"certify", "verify", "validate"}),
    frozenset({"publish", "release"}),
    frozenset({"draft", "scaffold"}),
    frozenset({"audit", "inspect"}),
    frozenset({"export", "dump"}),
)
SYNONYM_TOOL_PREFIX_GROUPS: Tuple[frozenset[str], ...] = (
    frozenset({"diag", "trial", "diagnose"}),
    frozenset({"certify", "verify", "validate"}),
)
_STAGE_ENUM_HINTS = ("stage", "phase", "mode", "framework", "profile", "status", "tier")
_STAGE_HEADING_RE = re.compile(r"(?im)^#{2,4}\s+(?:Stage\s+(\d+[a-z]?)|阶段\s*([0-9一二三四五六七八九十]+[a-z]?))\s*[：:·\-—\s]+(.+?)\s*$")
_SKIP_WS_DIRS = frozenset({
    "GewuSpace", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs",
    "vendor", "demo", "build", "dist", "logs", "backups", "instances", "outputs",
})


def _norm_tok(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(s or "").strip().lower())


def _norm_gate_id(gid: str) -> str:
    s = str(gid or "").strip().upper()
    m = re.fullmatch(r"([A-Z]+)0*([0-9]+)(.*)", s)
    return f"{m.group(1)}{m.group(2)}{m.group(3)}" if m else s


def _strip_gewu(did: str) -> str:
    s = str(did or "").strip()
    return s[4:] if s.lower().startswith("gewu") and len(s) > 4 else s


def _damerau_le1(a: str, b: str) -> bool:
    """Return True if Damerau-Levenshtein distance between a and b is <= 1 (catches transpositions like trial/trail)."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        diffs = [i for i in range(la) if a[i] != b[i]]
        if len(diffs) == 1:
            return True
        if len(diffs) == 2:
            i, j = diffs
            return j == i + 1 and a[i] == b[j] and a[j] == b[i]
        return False
    short, long_ = (a, b) if la < lb else (b, a)
    i = j = skipped = 0
    while i < len(short) and j < len(long_):
        if short[i] == long_[j]:
            i += 1
            j += 1
        elif skipped == 0:
            skipped = 1
            j += 1
        else:
            return False
    return True


def _is_plural_twin(a: str, b: str) -> bool:
    if a == b or min(len(a), len(b)) < 4:
        return False
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    return long_ in (f"{short}s", f"{short}es") or (short.endswith("y") and long_ == f"{short[:-1]}ies")


def _same_synonym_group(a: str, b: str, groups: Sequence[frozenset[str]]) -> bool:
    if a == b:
        return False
    la, lb = a.lower(), b.lower()
    return any(la in g and lb in g for g in groups)


def _add(
    out: List[Dict[str, Any]],
    *,
    severity: str,
    code: str,
    namespace: str,
    target: str,
    path: str,
    title: str,
    detail: str,
    remediation: str,
) -> None:
    out.append({
        "severity": severity,
        "category": "naming_clarity",
        "code": code,
        "namespace": namespace,
        "target": target,
        "path": path,
        "title": title,
        "detail": detail,
        "remediation": remediation,
    })


def _read_skill_name(skill_md: Path) -> str:
    if not skill_md.is_file() or skill_md.is_symlink():
        return ""
    raw = skill_md.read_text("utf-8", errors="ignore").replace("\r\n", "\n")
    if not raw.startswith("---\n") or "\n---\n" not in raw[4:]:
        return ""
    hdr = raw[4 : raw.find("\n---\n", 4)]
    m = re.search(r'^\s*name\s*:\s*["\']?([^\n"\'#]+?)["\']?\s*$', hdr, re.M)
    return m.group(1).strip() if m else ""


def _read_domain_cfg_minimal(dom_dir: Path) -> Dict[str, Any]:
    """Read domain metadata, gates, objects, statuses & enums without importing sealed runtime."""
    dmd = dom_dir / "DOMAIN.md"
    raw_dmd = dmd.read_text("utf-8", errors="ignore").replace("\r\n", "\n") if dmd.is_file() and not dmd.is_symlink() else ""
    hdr = raw_dmd[4 : raw_dmd.find("\n---\n", 4)] if (raw_dmd.startswith("---\n") and "\n---\n" in raw_dmd[4:]) else ""
    body_dmd = raw_dmd[raw_dmd.find("\n---\n", 4) + 5 :] if hdr else raw_dmd
    pk = lambda k, d="": (m.group(1).strip() if (m := re.search(rf'^\s*{k}\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', hdr, re.M)) else d)
    domain_id = pk("domain_id", dom_dir.name)
    cli_alias = pk("cli_alias", dom_dir.name.lower())

    gates: List[Dict[str, str]] = []
    gfile = dom_dir / "schema/gates.yaml"
    if gfile.is_file() and not gfile.is_symlink():
        cur_g: Optional[Dict[str, str]] = None
        for ln in gfile.read_text("utf-8", errors="ignore").splitlines():
            if m_id := re.match(r'^\s*-\s*id\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?', ln):
                cur_g = {"id": m_id.group(1), "name": ""}
                gates.append(cur_g)
            elif cur_g is not None and (m_nm := re.match(r'^\s*name\s*:\s*["\']?([^"\'#\r\n]+)["\']?', ln)):
                if not cur_g["name"]:
                    cur_g["name"] = m_nm.group(1).strip()

    objects: Dict[str, Dict[str, Any]] = {}
    for sf_name in ("meta.yaml", "lifecycle.yaml"):
        sf = dom_dir / "schema" / sf_name
        if not sf.is_file() or sf.is_symlink():
            continue
        in_objs = False
        cur_obj = ""
        in_enums = False
        for ln in sf.read_text("utf-8", errors="ignore").splitlines():
            if not ln.strip() or ln.lstrip().startswith("#"):
                continue
            ind = len(ln) - len(ln.lstrip(" "))
            if ind == 0:
                in_objs = ln.strip().startswith("objects:")
                cur_obj = ""
                in_enums = False
                continue
            if not in_objs:
                continue
            if ind == 2 and re.match(r"^\s{2}([a-z][a-z0-9_]*)\s*:\s*$", ln):
                cur_obj = ln.strip().rstrip(":")
                objects.setdefault(cur_obj, {"prefix": "", "statuses": [], "enums": {}})
                in_enums = False
                continue
            if not cur_obj:
                continue
            if ind == 4:
                in_enums = ln.strip().startswith("enums:")
                if m_p := re.match(r'^\s{4}prefix\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?', ln):
                    objects[cur_obj]["prefix"] = m_p.group(1).strip()
                elif m_st := re.match(r"^\s{4}statuses\s*:\s*\[([^\]]*)\]", ln):
                    vals = [x.strip().strip("\"'") for x in m_st.group(1).split(",") if x.strip().strip("\"'")]
                    if vals:
                        objects[cur_obj]["statuses"] = vals
            elif ind == 6 and in_enums:
                if m_en := re.match(r"^\s{6}([a-z][a-z0-9_]*)\s*:\s*\[([^\]]*)\]", ln):
                    vals = [x.strip().strip("\"'") for x in m_en.group(2).split(",") if x.strip().strip("\"'")]
                    if vals:
                        objects[cur_obj]["enums"][m_en.group(1)] = vals

    stages: List[Tuple[str, str]] = []
    for m_st in _STAGE_HEADING_RE.finditer(body_dmd):
        num = (m_st.group(1) or m_st.group(2) or "").strip()
        title = re.sub(r"[（(].*?[）)]", "", m_st.group(3)).strip()
        if num and title:
            stages.append((num, title))

    skills: List[Tuple[str, str]] = []
    sk_root = dom_dir / "skills"
    if sk_root.is_dir() and not sk_root.is_symlink():
        for sd in sorted(sk_root.iterdir()):
            if sd.is_dir() and not sd.is_symlink() and not sd.name.startswith("."):
                skills.append((sd.name, _read_skill_name(sd / "SKILL.md")))

    tools: List[Tuple[str, str]] = []
    for sub in ("tools", "hooks"):
        td = dom_dir / sub
        if td.is_dir() and not td.is_symlink():
            for fp in sorted(td.glob("*.py")):
                if fp.is_file() and not fp.is_symlink() and fp.name != "__init__.py":
                    tools.append((sub, fp.stem))
    if sk_root.is_dir() and not sk_root.is_symlink():
        for sc in sorted(sk_root.glob("*/scripts/*.py")):
            if sc.is_file() and not sc.is_symlink() and sc.name != "__init__.py":
                tools.append((f"skills/{sc.parents[1].name}/scripts", sc.stem))

    return {
        "domain_id": domain_id,
        "cli_alias": cli_alias,
        "gates": gates,
        "objects": objects,
        "stages": stages,
        "skills": skills,
        "tools": tools,
    }


def _check_single_domain(
    out: List[Dict[str, Any]],
    meta: Mapping[str, Any],
    *,
    pack_ids: Set[str],
    rel_prefix: str,
) -> None:
    did = str(meta["domain_id"])
    alias = str(meta["cli_alias"])
    al_lo = alias.lower()

    # 1. Domain alias reserved / pack collision
    if al_lo in RESERVED_DOMAIN_ALIASES:
        _add(
            out, severity="P0", code="NAMING_DOMAIN_RESERVED_ALIAS", namespace="domain",
            target=did, path=f"{rel_prefix}DOMAIN.md",
            title=f"域别名 '{alias}' 占用系统保留词",
            detail=f"cli_alias='{alias}' 与空间网关或微内核保留命令重名，会导致调用路由歧义。",
            remediation="更换为独有的业务领域英文短别名。",
        )
    if al_lo in pack_ids:
        _add(
            out, severity="P1", code="NAMING_DOMAIN_PACK_COLLISION", namespace="domain",
            target=did, path=f"{rel_prefix}DOMAIN.md",
            title=f"域别名 '{alias}' 与共享技能包 packs/{alias} 重名",
            detail=f"业务域别名与共享包标识冲突，容易误触发共享包技能。",
            remediation="调整域 cli_alias 或共享包 ID，保持两类命名空间互斥。",
        )

    # 2. Skills naming
    skills: List[Tuple[str, str]] = list(meta["skills"])
    suffix_entries: List[Tuple[str, str, str]] = []
    for folder, fm_name in skills:
        if fm_name and fm_name != folder:
            _add(
                out, severity="P1", code="NAMING_SKILL_FRONTMATTER_MISMATCH", namespace="skill",
                target=did, path=f"{rel_prefix}skills/{folder}/SKILL.md",
                title=f"技能目录 '{folder}' 与 frontmatter name '{fm_name}' 不一致",
                detail=f"目录名 {folder} != SKILL.md 声明的 name={fm_name}。",
                remediation="统一技能目录名与 SKILL.md 的 name 字段。",
            )
        if not folder.startswith(f"{al_lo}-"):
            _add(
                out, severity="P1", code="NAMING_SKILL_PREFIX_MISSING", namespace="skill",
                target=did, path=f"{rel_prefix}skills/{folder}/SKILL.md",
                title=f"技能 '{folder}' 缺少域别名前缀 '{al_lo}-'",
                detail=f"未加域前缀的技能会在 .agents/skills/ 全局池中与其他域或 packs/ 冲突。",
                remediation=f"重命名为 '{al_lo}-<动词>' 形式。",
            )
            suf = folder
        else:
            suf = folder[len(al_lo) + 1 :]
            if suf.lower() == al_lo:
                _add(
                    out, severity="P1", code="NAMING_SKILL_TAUTOLOGY", namespace="skill",
                    target=did, path=f"{rel_prefix}skills/{folder}/SKILL.md",
                    title=f"技能名 '{folder}' 重复叠加域别名（叠词混淆）",
                    detail=f"技能后缀 '{suf}' 与域别名 '{al_lo}' 相同，容易混淆主命令与具体技能。",
                    remediation=f"改用更具体的动作后缀（如 '{al_lo}-walkthrough'）。",
                )
        if folder in pack_ids:
            _add(
                out, severity="P0", code="NAMING_SKILL_PACK_COLLISION", namespace="skill",
                target=did, path=f"{rel_prefix}skills/{folder}/SKILL.md",
                title=f"域技能 '{folder}' 与共享包 packs/{folder} 同名覆盖",
                detail=f"会在 .agents/skills/{folder} 引发符号链接覆盖冲突。",
                remediation=f"为域技能加上域前缀 '{al_lo}-{folder}'。",
            )
        suffix_entries.append((folder, suf, _norm_tok(suf)))

    for i in range(len(suffix_entries)):
        f1, s1, n1 = suffix_entries[i]
        for j in range(i + 1, len(suffix_entries)):
            f2, s2, n2 = suffix_entries[j]
            reason = ""
            if n1 == n2:
                reason = f"归一化后缀相同（'{s1}' vs '{s2}'）"
            elif _is_plural_twin(n1, n2):
                reason = f"单复数相近混淆（'{s1}' vs '{s2}'）"
            elif min(len(n1), len(n2)) >= 4 and _damerau_le1(n1, n2):
                reason = f"拼写编辑距离 <= 1（'{s1}' vs '{s2}'）"
            elif _same_synonym_group(s1, s2, SYNONYM_ACTION_GROUPS):
                reason = f"近义动作词冲突（'{s1}' 与 '{s2}' 易致 Agent 误选技能）"
            if reason:
                _add(
                    out, severity="P1", code="NAMING_SKILL_CONFUSABLE", namespace="skill",
                    target=did, path=f"{rel_prefix}skills/{f1}/SKILL.md",
                    title=f"域内技能名相近混淆：'{f1}' 与 '{f2}'",
                    detail=reason + "。",
                    remediation="合并重叠技能或改用职责边界清晰的互斥动词后缀。",
                )

    # 3. Tools & hooks naming
    tools: List[Tuple[str, str]] = list(meta["tools"])
    for sub, stem in tools:
        lo = stem.lower()
        if lo in RESERVED_TOOL_STEMS:
            _add(
                out, severity="P1", code="NAMING_TOOL_RESERVED_CMD", namespace="tool",
                target=did, path=f"{rel_prefix}{sub}/{stem}.py",
                title=f"工具脚本 '{sub}/{stem}.py' 与微内核标准命令重名",
                detail=f"脚本名 '{stem}' 与内核保留词冲突，容易混淆盒内命令与盒外脚本。",
                remediation="使用带业务语境的组合脚本名。",
            )
        if lo == al_lo:
            _add(
                out, severity="P2", code="NAMING_TOOL_ALIAS_COLLISION", namespace="tool",
                target=did, path=f"{rel_prefix}{sub}/{stem}.py",
                title=f"工具脚本 '{sub}/{stem}.py' 与域别名 '{al_lo}' 同名",
                detail=f"脚本名与域命令别名相同，增加调用语义混淆。",
                remediation="改为描述具体职责的动作+对象脚本名。",
            )
    for i in range(len(tools)):
        sub1, st1 = tools[i]
        n1 = _norm_tok(st1)
        p1 = st1.split("_", 1)
        for j in range(i + 1, len(tools)):
            sub2, st2 = tools[j]
            n2 = _norm_tok(st2)
            p2 = st2.split("_", 1)
            code, reason = "", ""
            if n1 == n2:
                code = "NAMING_TOOL_COLLISION"
                reason = f"跨目录重名脚本（'{sub1}/{st1}.py' 与 '{sub2}/{st2}.py'）"
            elif _is_plural_twin(n1, n2):
                code = "NAMING_TOOL_CONFUSABLE"
                reason = f"脚本名仅差单复数（'{st1}.py' 与 '{st2}.py'）"
            elif min(len(n1), len(n2)) >= 5 and _damerau_le1(n1, n2):
                code = "NAMING_TOOL_CONFUSABLE"
                reason = f"脚本名编辑距离 <= 1（'{st1}.py' 与 '{st2}.py'）"
            elif len(p1) == 2 and len(p2) == 2 and p1[1] == p2[1] and _same_synonym_group(p1[0], p2[0], SYNONYM_TOOL_PREFIX_GROUPS):
                code = "NAMING_TOOL_CONFUSABLE"
                reason = f"近义前缀工具并存（'{st1}.py' 与 '{st2}.py'）"
            if reason:
                _add(
                    out, severity="P1", code=code, namespace="tool",
                    target=did, path=f"{rel_prefix}{sub1}/{st1}.py",
                    title=f"工具/探针名相近混淆：'{st1}.py' 与 '{st2}.py'",
                    detail=reason + "。",
                    remediation="保留唯一标准工具名，移除或改名混淆脚本。",
                )

    # 4. Gates naming
    gates: List[Dict[str, str]] = list(meta["gates"])
    obj_prefixes = {str(v.get("prefix") or "").upper(): k for k, v in meta["objects"].items() if v.get("prefix")}
    gate_ids_norm: Dict[str, str] = {}
    for g in gates:
        gid = g["id"]
        ng = _norm_gate_id(gid)
        if ng in gate_ids_norm:
            _add(
                out, severity="P0", code="NAMING_GATE_ID_COLLISION", namespace="gate",
                target=did, path=f"{rel_prefix}schema/gates.yaml",
                title=f"门禁编号重复或等价混淆：'{gate_ids_norm[ng]}' 与 '{gid}'",
                detail=f"门禁 ID 归一化后同为 '{ng}'。",
                remediation="为每道门禁分配唯一连续编号（如 G1、G2、G3）。",
            )
        else:
            gate_ids_norm[ng] = gid
        if gid.upper() in obj_prefixes:
            _add(
                out, severity="P1", code="NAMING_GATE_PREFIX_COLLISION", namespace="gate",
                target=did, path=f"{rel_prefix}schema/gates.yaml",
                title=f"门禁编号 '{gid}' 与对象前缀冲突",
                detail=f"门禁 ID '{gid}' 与对象 '{obj_prefixes[gid.upper()]}' 的编号前缀相同。",
                remediation="门禁编号统一使用 G1..Gn，避免与业务卡片前缀重名。",
            )
    for i in range(len(gates)):
        g1, nm1 = gates[i]["id"], re.sub(r"[（(].*?[）)]", "", gates[i]["name"]).strip()
        for j in range(i + 1, len(gates)):
            g2, nm2 = gates[j]["id"], re.sub(r"[（(].*?[）)]", "", gates[j]["name"]).strip()
            if not nm1 or not nm2:
                continue
            sim = SequenceMatcher(None, nm1, nm2).ratio()
            contained = min(len(nm1), len(nm2)) >= 4 and (nm1 in nm2 or nm2 in nm1)
            if nm1 == nm2 or contained or sim >= 0.80:
                _add(
                    out, severity="P1", code="NAMING_GATE_NAME_CONFUSABLE", namespace="gate",
                    target=did, path=f"{rel_prefix}schema/gates.yaml",
                    title=f"门禁名称相近混淆：{g1} 与 {g2}",
                    detail=f"门禁 {g1}（'{gates[i]['name']}'）与 {g2}（'{gates[j]['name']}'）高度雷同（相似度 {sim:.2f}）。",
                    remediation="使用各自阶段的独特核心产出物与验收动作区分门禁名称。",
                )

    # 5. Stages, statuses & mode/phase enums naming
    stages: List[Tuple[str, str]] = list(meta["stages"])
    seen_snum: Dict[str, str] = {}
    for snum, stitle in stages:
        sn_lo = snum.lower()
        if sn_lo in seen_snum and seen_snum[sn_lo] != stitle:
            _add(
                out, severity="P1", code="NAMING_STAGE_DUPLICATE", namespace="stage",
                target=did, path=f"{rel_prefix}DOMAIN.md",
                title=f"阶段编号重复冲突：Stage {snum}",
                detail=f"DOMAIN.md 中 Stage {snum} 同时对应 '{seen_snum[sn_lo]}' 与 '{stitle}'。",
                remediation="统一阶段编号与标题，确保一一对应。",
            )
        seen_snum[sn_lo] = stitle
    for i in range(len(stages)):
        n1, t1 = stages[i]
        for j in range(i + 1, len(stages)):
            n2, t2 = stages[j]
            if n1.lower() == n2.lower():
                continue
            sim = SequenceMatcher(None, t1, t2).ratio()
            if t1 == t2 or sim >= 0.80:
                _add(
                    out, severity="P1", code="NAMING_STAGE_CONFUSABLE", namespace="stage",
                    target=did, path=f"{rel_prefix}DOMAIN.md",
                    title=f"阶段标题相近混淆：Stage {n1} 与 Stage {n2}",
                    detail=f"Stage {n1}（'{t1}'）与 Stage {n2}（'{t2}'）标题高度雷同（相似度 {sim:.2f}）。",
                    remediation="区分各阶段核心职责，避免近义或重复阶段名。",
                )

    # 5b. Object type names & prefixes uniqueness / anti-confusion
    obj_items = sorted(meta["objects"].items())
    for i in range(len(obj_items)):
        o1, ov1 = obj_items[i]
        no1, p1 = _norm_tok(o1), str(ov1.get("prefix") or "").upper()
        for j in range(i + 1, len(obj_items)):
            o2, ov2 = obj_items[j]
            no2, p2 = _norm_tok(o2), str(ov2.get("prefix") or "").upper()
            if p1 and p2 and p1 == p2:
                _add(
                    out, severity="P0", code="NAMING_OBJECT_PREFIX_COLLISION", namespace="stage",
                    target=did, path=f"{rel_prefix}schema/meta.yaml",
                    title=f"对象编号前缀冲突：'{o1}' 与 '{o2}' 共用前缀 '{p1}'",
                    detail="两类业务对象共用相同卡片 ID 前缀，会导致卡片身份解析混淆。",
                    remediation="为每类业务对象分配唯一的 2–5 位大写前缀。",
                )
            if no1 == no2 or _is_plural_twin(no1, no2) or (min(len(no1), len(no2)) >= 5 and _damerau_le1(no1, no2)):
                _add(
                    out, severity="P1", code="NAMING_OBJECT_TYPE_CONFUSABLE", namespace="stage",
                    target=did, path=f"{rel_prefix}schema/meta.yaml",
                    title=f"对象类型名相近混淆：'{o1}' 与 '{o2}'",
                    detail="对象类型名归一化重复、仅差单复数或拼写编辑距离 <= 1。",
                    remediation="使用语义明确且拼写明显区分的对象类型名。",
                )

    gate_id_set = {g["id"].upper() for g in gates}
    for obj_name, ov in meta["objects"].items():
        if obj_name.upper() in gate_id_set:
            _add(
                out, severity="P1", code="NAMING_CROSS_NAMESPACE_COLLISION", namespace="stage",
                target=did, path=f"{rel_prefix}schema/meta.yaml",
                title=f"对象类型名 '{obj_name}' 与门禁编号重名",
                detail=f"对象名与门禁编号冲突，易引起语义混淆。",
                remediation="更换对象类型名或门禁编号。",
            )
        token_lists: List[Tuple[str, List[str]]] = []
        if ov.get("statuses"):
            token_lists.append((f"{obj_name}.statuses", list(ov["statuses"])))
        for ek, ev in (ov.get("enums") or {}).items():
            if any(h in ek.lower() for h in _STAGE_ENUM_HINTS):
                token_lists.append((f"{obj_name}.enums.{ek}", list(ev)))
        for lbl, vals in token_lists:
            for v in vals:
                if v.upper() in gate_id_set:
                    _add(
                        out, severity="P1", code="NAMING_CROSS_NAMESPACE_COLLISION", namespace="stage",
                        target=did, path=f"{rel_prefix}schema/meta.yaml",
                        title=f"阶段/状态枚举值 '{v}' 与门禁编号重名（{lbl}）",
                        detail=f"枚举值 '{v}' 与本域门禁 ID 重合。",
                        remediation="采用清晰的语义阶段词，不与门禁 ID 同名。",
                    )
            for i in range(len(vals)):
                v1, n1 = vals[i], _norm_tok(vals[i])
                for j in range(i + 1, len(vals)):
                    v2, n2 = vals[j], _norm_tok(vals[j])
                    reason = ""
                    if n1 == n2:
                        reason = f"归一化重复（'{v1}' vs '{v2}'）"
                    elif _is_plural_twin(n1, n2):
                        reason = f"单复数相近混淆（'{v1}' vs '{v2}'）"
                    elif min(len(n1), len(n2)) >= 5 and _damerau_le1(n1, n2):
                        reason = f"拼写编辑距离 <= 1（'{v1}' vs '{v2}'）"
                    elif _same_synonym_group(v1, v2, SYNONYM_ACTION_GROUPS):
                        reason = f"近义动词枚举冲突（'{v1}' vs '{v2}'）"
                    if reason:
                        _add(
                            out, severity="P1", code="NAMING_STAGE_ENUM_CONFUSABLE", namespace="stage",
                            target=did, path=f"{rel_prefix}schema/meta.yaml",
                            title=f"阶段/状态枚举相近混淆（{lbl}）：'{v1}' 与 '{v2}'",
                            detail=reason + "。",
                            remediation="精简或重命名为语义互斥的阶段/状态值。",
                        )


def _check_cross_domain_names(
    out: List[Dict[str, Any]],
    dom_metas: Sequence[Tuple[str, Mapping[str, Any]]],
    *,
    focus_domain: str = "",
) -> None:
    """Check domain_id, cli_alias and global skill collisions across domains."""
    focus_lo = focus_domain.casefold()
    # Domain ID & CLI alias collisions / near-misses
    for i in range(len(dom_metas)):
        p1, m1 = dom_metas[i]
        d1, a1 = str(m1["domain_id"]), str(m1["cli_alias"])
        sd1, na1 = _norm_tok(_strip_gewu(d1)), _norm_tok(a1)
        for j in range(i + 1, len(dom_metas)):
            p2, m2 = dom_metas[j]
            d2, a2 = str(m2["domain_id"]), str(m2["cli_alias"])
            if focus_lo and d1.casefold() != focus_lo and d2.casefold() != focus_lo:
                continue
            sd2, na2 = _norm_tok(_strip_gewu(d2)), _norm_tok(a2)
            tgt = focus_domain or d1
            tpath = p1 if (not focus_lo or d1.casefold() == focus_lo) else p2
            if d1.casefold() == d2.casefold() or a1.casefold() == a2.casefold():
                _add(
                    out, severity="P0", code="NAMING_DOMAIN_DUPLICATE", namespace="domain",
                    target=tgt, path=f"{tpath}DOMAIN.md",
                    title=f"域名或别名冲突：'{d1}'({a1}) 与 '{d2}'({a2})",
                    detail="两个业务域使用了相同的 domain_id 或 cli_alias。",
                    remediation="为新域分配全局唯一的 domain_id 与 cli_alias。",
                )
            elif (
                (min(len(sd1), len(sd2)) >= 4 and (_damerau_le1(sd1, sd2) or _is_plural_twin(sd1, sd2)))
                or (min(len(na1), len(na2)) >= 4 and (_damerau_le1(na1, na2) or _is_plural_twin(na1, na2)))
                or _same_synonym_group(a1, a2, SYNONYM_ACTION_GROUPS)
            ):
                _add(
                    out, severity="P1", code="NAMING_DOMAIN_CONFUSABLE", namespace="domain",
                    target=tgt, path=f"{tpath}DOMAIN.md",
                    title=f"域名或别名相近混淆：'{d1}'({a1}) 与 '{d2}'({a2})",
                    detail="两域核心词拼写编辑距离 <= 1、仅差单复数或属于近义动作词，易导致调用误路由。",
                    remediation="选用辨识度更高、拼写与语义明显区分的域名与 cli_alias。",
                )

    # Global skill namespace collisions across domains + Forge workshop-vs-peer-alias collision
    ws_cmds: Set[str] = set()
    for pfx, m in dom_metas:
        if str(m["domain_id"]) == "GewuForge":
            ws_cmds = {f[len("forge-") :].lower() for f, _ in m["skills"] if f.lower().startswith("forge-")}
    peer_aliases = {str(m["cli_alias"]).lower(): str(m["domain_id"]) for _, m in dom_metas if str(m["domain_id"]) != "GewuForge"}
    for w_suf in sorted(ws_cmds):
        if w_suf in peer_aliases and w_suf != "audit":
            if focus_lo and focus_lo not in ("gewuforge", peer_aliases[w_suf].casefold()):
                continue
            _add(
                out, severity="P1", code="NAMING_WORKSHOP_ALIAS_COLLISION", namespace="domain",
                target="GewuForge", path=f"GewuForge/skills/forge-{w_suf}/SKILL.md",
                title=f"母机技能 'forge-{w_suf}' 与独立域 {peer_aliases[w_suf]} 别名 '{w_suf}' 冲突",
                detail=f"独立域 {peer_aliases[w_suf]} 已在总线上占用别名 '{w_suf}'，母机工坊禁止复用同名动词造成总线歧义。",
                remediation=f"将独立域能力收口至 ./gewu.command {w_suf} run，母机改用互斥动词（如 certify）。",
            )
    sk_owners: Dict[str, List[Tuple[str, str]]] = {}
    for pfx, m in dom_metas:
        did = str(m["domain_id"])
        for folder, _ in m["skills"]:
            sk_owners.setdefault(folder.lower(), []).append((did, f"{pfx}skills/{folder}/SKILL.md"))
    for sk_lo, owners in sorted(sk_owners.items()):
        if len(owners) > 1:
            if focus_lo and all(d.casefold() != focus_lo for d, _ in owners):
                continue
            d_list = ", ".join(d for d, _ in owners)
            tgt = focus_domain or owners[0][0]
            tpath = next((p for d, p in owners if d.casefold() == focus_lo), owners[0][1])
            _add(
                out, severity="P0", code="NAMING_SKILL_COLLISION", namespace="skill",
                target=tgt, path=tpath,
                title=f"跨域技能名冲突：'{sk_lo}' 同时存在于 {d_list}",
                detail="多个业务域声明了同名技能，会在 .agents/skills/ 中相互覆盖。",
                remediation="确保各域技能均携带各自唯一的 <cli_alias>- 前缀。",
            )


def _discover_workspace_peers(ws: Path, *, exclude_domain_id: str = "") -> Tuple[List[Tuple[str, Dict[str, Any]]], Set[str]]:
    peers: List[Tuple[str, Dict[str, Any]]] = []
    ex_lo = exclude_domain_id.casefold()
    if ws.is_dir():
        for ch in sorted(ws.iterdir()):
            if not ch.is_dir() or ch.name.startswith(".") or ch.name in _SKIP_WS_DIRS or ch.is_symlink():
                continue
            if (ch / "DOMAIN.md").is_file() and not (ch / "DOMAIN.md").is_symlink():
                meta = _read_domain_cfg_minimal(ch)
                if ex_lo and str(meta["domain_id"]).casefold() == ex_lo:
                    continue
                peers.append((f"{ch.name}/", meta))
    pack_ids: Set[str] = set()
    pk_dir = ws / "packs"
    if pk_dir.is_dir() and not pk_dir.is_symlink():
        for pd in sorted(pk_dir.iterdir()):
            if pd.is_dir() and not pd.name.startswith("."):
                pack_ids.add(pd.name.lower())
    return peers, pack_ids


def lint_domain_naming(
    domain_dir: Path,
    *,
    workspace_root: Optional[Path] = None,
    extra_peers: Optional[Sequence[Path]] = None,
) -> Dict[str, Any]:
    """Lint a single candidate or online domain (plus cross-domain checks against workspace peers)."""
    meta = _read_domain_cfg_minimal(domain_dir)
    did = str(meta["domain_id"])
    findings: List[Dict[str, Any]] = []
    peers: List[Tuple[str, Dict[str, Any]]] = []
    pack_ids: Set[str] = set()
    if workspace_root is not None and workspace_root.is_dir():
        peers, pack_ids = _discover_workspace_peers(workspace_root, exclude_domain_id=did)
    for ep in (extra_peers or ()):
        if ep.is_dir() and (ep / "DOMAIN.md").is_file():
            em = _read_domain_cfg_minimal(ep)
            if str(em["domain_id"]).casefold() != did.casefold():
                peers.append((f"{ep.name}/", em))
    _check_single_domain(findings, meta, pack_ids=pack_ids, rel_prefix="")
    _check_cross_domain_names(findings, [("", meta), *peers], focus_domain=did)
    blocking = [f for f in findings if f["severity"] in ("P0", "P1")]
    return {
        "ok": not blocking,
        "domain_id": did,
        "cli_alias": meta["cli_alias"],
        "findings": findings,
        "errors": [f"{f['code']}: {f['title']}（{f['detail']}）" for f in blocking],
    }


def lint_workspace_naming(ws: Path, target: str = "all") -> List[Dict[str, Any]]:
    """Audit naming clarity across all online domains (or a specific target) in a workspace."""
    peers, pack_ids = _discover_workspace_peers(ws)
    findings: List[Dict[str, Any]] = []
    t_lo = str(target or "all").strip().casefold()
    for pfx, meta in peers:
        if t_lo in ("all", "gewuspace") or str(meta["domain_id"]).casefold() == t_lo:
            _check_single_domain(findings, meta, pack_ids=pack_ids, rel_prefix=pfx)
    _check_cross_domain_names(
        findings,
        peers,
        focus_domain=("" if t_lo in ("all", "gewuspace") else target),
    )
    if t_lo in ("all", "gewuspace"):
        p_sorted = sorted(pack_ids)
        for i in range(len(p_sorted)):
            p1, n1 = p_sorted[i], _norm_tok(p_sorted[i])
            for j in range(i + 1, len(p_sorted)):
                p2, n2 = p_sorted[j], _norm_tok(p_sorted[j])
                if n1 == n2 or _is_plural_twin(n1, n2) or (min(len(n1), len(n2)) >= 5 and _damerau_le1(n1, n2)):
                    _add(
                        findings, severity="P1", code="NAMING_PACK_CONFUSABLE", namespace="skill",
                        target=f"packs/{p1}", path=f"packs/{p1}/PACK.yaml",
                        title=f"共享技能包名相近混淆：'{p1}' 与 '{p2}'",
                        detail="两共享包名称仅差单复数、分隔符或 1 个字符，易致引用错误。",
                        remediation="合并重叠共享包或使用区分度更高的 pack_id。",
                    )
    return findings
