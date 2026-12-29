#!/usr/bin/env python3
"""Read-only call-chain, static anti-pattern & volume hygiene efficiency diagnostics for GewuForge.

Merged from legacy GewuAudit `call-chain-efficiency` into `forge check [--efficiency]`, and
modernized to support both `S10-system`/`G02-source`/`G03-slices`/`G03-sandbox` and legacy
`90-system`/`20-library`/`21-slices`/`30-sandbox` layouts.
"""
from __future__ import annotations

import ast
import json
import os
import re
import statistics
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

_SKIP_VOL_PARTS = frozenset({
    "G03-sandbox",
    "30-sandbox",
    "_shadows",
    "_rehearsals",
    ".git",
    "__pycache__",
})
_COLD_STATUSES = frozenset({"superseded", "offline", "retired", "declined"})
_PUT_CMD_RE = re.compile(r"(?:^\s*|\bgewu(?:\.command)?\s+[a-z0-9_-]+\s+)put\b")
_CP_GW_RE = re.compile(r"(?:^|[\s;&|()])(?:\./|\.\\)?gewu(?:\.command|\.cmd)?\b", re.I)
_CP_CORRECTION_RE = re.compile(r"(?:不对|错了|重做|重新来|别改|不要改|不要这么|撤销|改错了|理解错了|不是这样|(?i:\b(?:wrong|revert|undo|stop doing|don'?t do that)\b))")
_SYS_LOG_REL_CANDS = (
    ("S10-system/logs/devlog.jsonl", "90-system/logs/devlog.jsonl"),
    ("S10-system/logs/trace-debug.jsonl", "90-system/logs/trace-debug.jsonl"),
)


def _is_link(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        if os.name == "nt":
            return bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)
        return False
    except OSError:
        return False


def _add(
    out: List[Dict[str, Any]],
    *,
    severity: str,
    category: str,
    code: str,
    target: str,
    path: str,
    title: str,
    detail: str,
    remediation: str,
) -> None:
    out.append({
        "severity": severity,
        "category": category,
        "code": code,
        "target": target,
        "path": path,
        "title": title,
        "detail": detail,
        "remediation": remediation,
    })


def _ts_sec(ts: str) -> Optional[float]:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _flag_val(argv: Sequence[Any], key: str) -> str:
    for idx, tok in enumerate(argv):
        s_tok = str(tok)
        if s_tok == key and idx + 1 < len(argv):
            return str(argv[idx + 1])
        if s_tok.startswith(f"{key}="):
            return s_tok.split("=", 1)[1]
    return ""


def check_domain_static_efficiency(dom_dir: Path, did: str) -> Tuple[List[Dict[str, Any]], bool, bool, bool]:
    """Zero-volume-IO static efficiency checks on a single domain package."""
    out: List[Dict[str, Any]] = []
    lay_p = dom_dir / "schema/layout.yaml"
    lay = lay_p.read_text("utf-8", errors="ignore") if lay_p.is_file() else ""
    is_single = bool(re.search(r'^\s*scope_mode\s*:\s*["\']?singleton["\']?\s*$', lay, re.M))

    gates_p = dom_dir / "schema/gates.yaml"
    gtxt = gates_p.read_text("utf-8", errors="ignore") if gates_p.is_file() else ""
    gates: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    for ln in gtxt.splitlines():
        m_id = re.match(r'^\s*-\s*id\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', ln)
        if m_id:
            cur = {"id": m_id.group(1), "scope": "instance", "deps": [], "hooks": [], "req": []}
            gates.append(cur)
            continue
        if cur is None:
            continue
        for fk, rx in (
            ("scope", r'^\s*gate_scope\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$'),
            ("deps", r"^\s*depends_on\s*:\s*\[(.*?)\]\s*$"),
            ("hooks", r"^\s*hooks\s*:\s*\[(.*?)\]\s*$"),
            ("req", r"^\s*required_objects\s*:\s*\[(.*?)\]\s*$"),
        ):
            m = re.match(rx, ln)
            if m:
                if fk == "scope":
                    cur[fk] = m.group(1)
                else:
                    cur[fk] = [x.strip().strip("\"'") for x in m.group(1).split(",") if x.strip()]

    gmap = {g["id"]: g for g in gates}
    has_hooks = any(g["hooks"] for g in gates)
    has_src_dep = False

    if is_single:
        for g in gates:
            bad = [
                d for d in g["deps"]
                if d in gmap and g["scope"] == "package" and gmap[d]["scope"] != "package"
            ]
            if bad:
                has_src_dep = has_src_dep or any("source" in gmap[d]["req"] for d in bad)
                _add(
                    out,
                    severity="P1",
                    category="singleton_gate_coupling",
                    code="FG_EFF_SINGLETON_GATE_COUPLING",
                    target=did,
                    path=f"{did}/schema/gates.yaml",
                    title=f"单例域包级门禁 {g['id']} 耦合全局实例门禁 {','.join(bad)}",
                    detail=(
                        f"scope_mode=singleton 下包级门禁 {g['id']} 依赖全局门禁 {','.join(bad)}，"
                        "每次单包验收均触发全库跨课题扫描并受异课题坏卡连坐。"
                    ),
                    remediation="将前置门禁下沉为 package 闭包作用域或在 blueprint.yaml 解耦全局门禁依赖。",
                )

        hooks_dir = dom_dir / "hooks"
        if hooks_dir.is_dir() and not _is_link(hooks_dir):
            for hp in sorted(hooks_dir.glob("*.py")):
                if not hp.is_file() or _is_link(hp):
                    continue
                src = hp.read_text("utf-8", errors="ignore")
                if "--package" not in src:
                    continue
                try:
                    tree = ast.parse(src)
                except SyntaxError:
                    continue
                w_ln = min(
                    (
                        n.lineno
                        for n in ast.walk(tree)
                        if isinstance(n, ast.Call)
                        and isinstance(n.func, ast.Attribute)
                        and n.func.attr in ("walk", "rglob")
                    ),
                    default=0,
                )
                p_ln = min(
                    (
                        n.lineno
                        for n in ast.walk(tree)
                        if isinstance(n, ast.Attribute) and n.attr == "package"
                    ),
                    default=999999,
                )
                if w_ln and w_ln < p_ln:
                    _add(
                        out,
                        severity="P1",
                        category="hook_ast_efficiency",
                        code="FG_EFF_HOOK_UNSCOPED_WALK",
                        target=did,
                        path=f"{did}/hooks/{hp.name}",
                        title=f"单例域探针 {hp.name} 先全库遍历后按 --package 过滤",
                        detail=(
                            f"{hp.name} 在 L{w_ln} 执行无界目录遍历，直至 L{p_ln} 才读取 args.package 过滤，"
                            "单次包级门禁引发 O(N) 全库重扫。"
                        ),
                        remediation="在传入 --package 时优先定位目标课题子树或按包闭包解析卡片，避免全卷盲扫。",
                    )

    skills_dir = dom_dir / "skills"
    if skills_dir.is_dir() and not _is_link(skills_dir):
        for smd in sorted(skills_dir.glob("*/SKILL.md")):
            if not smd.is_file() or _is_link(smd):
                continue
            streak = 0
            max_streak = 0
            for ln in smd.read_text("utf-8", errors="ignore").splitlines():
                if _PUT_CMD_RE.search(ln) and "--batch" not in ln and "--template" not in ln:
                    streak += 1
                    if streak > max_streak:
                        max_streak = streak
                elif ln.strip() and not ln.lstrip().startswith("#"):
                    streak = 0
            if max_streak >= 3:
                _add(
                    out,
                    severity="P2",
                    category="skill_call_chain",
                    code="FG_EFF_SKILL_SERIAL_EXAMPLE",
                    target=did,
                    path=f"{did}/skills/{smd.parent.name}/SKILL.md",
                    title="技能路书示例连续串行单卡 put",
                    detail=f"检出连续 {max_streak} 条单卡 put 命令示例而未示范 --batch 批量合并。",
                    remediation="将关联制卡示例合并为单次 `put --batch -` 与 `$alias` 事务。",
                )

    return out, is_single, has_hooks, has_src_dep


def _iter_volume_logs(vdir: Path, rel_patterns: Sequence[str]) -> List[Path]:
    found: List[Path] = []
    seen: Set[Path] = set()
    for pat in rel_patterns:
        for fp in sorted(vdir.rglob(pat)):
            if fp in seen or not fp.is_file() or _is_link(fp):
                continue
            if any(pt in _SKIP_VOL_PARTS for pt in fp.relative_to(vdir).parts):
                continue
            seen.add(fp)
            found.append(fp)
    return found


def _check_traces(out: List[Dict[str, Any]], vdir: Path, did: str) -> None:
    for dev_p in _iter_volume_logs(vdir, _SYS_LOG_REL_CANDS[0]):
        bursts = 0
        max_b = 0
        tot_p = 0
        cur_a = ""
        cur_t: Optional[float] = None
        cur_n = 0
        sample = ""
        rows: List[Dict[str, Any]] = []
        for ln in dev_p.read_text("utf-8", errors="ignore").splitlines():
            if not ln.strip().startswith("{"):
                continue
            try:
                rows.append(json.loads(ln))
            except json.JSONDecodeError:
                continue
        for row in [*rows, {"action": "_END"}]:
            ac = str(row.get("actor") or "")
            sm = str(row.get("summary") or "")
            ts = _ts_sec(str(row.get("ts") or ""))
            is_1p = row.get("action") == "put" and sm.startswith("saved ") and "," not in sm
            if is_1p and ac == cur_a and ts is not None and cur_t is not None and 0 <= (ts - cur_t) <= 30:
                cur_n += 1
                cur_t = ts
            else:
                if cur_n >= 4:
                    bursts += 1
                    max_b = max(max_b, cur_n)
                    tot_p += cur_n
                    if not sample:
                        sample = f"{cur_a}({cur_n}连发)"
                if is_1p:
                    cur_a, cur_t, cur_n = ac, ts, 1
                else:
                    cur_a, cur_t, cur_n = "", None, 0
        if bursts:
            _add(
                out,
                severity="P2",
                category="trace_call_chain",
                code="FG_EFF_SERIAL_PUT_BURST",
                target=did,
                path=f"vol://{did}/{dev_p.relative_to(vdir).as_posix()}",
                title=f"检出 {bursts} 组高频串行单卡 put 写入簇",
                detail=(
                    f"累计 {tot_p} 次单卡 put 可合并（最长 {max_b} 连发，样本：{sample}），"
                    "重复触发微内核全卷扫描与索引重算。"
                ),
                remediation="在技能与 Agent 调用链中改用单次 `put --batch -` + `$alias` 批量提交同阶段卡片。",
            )

    trace_files = _iter_volume_logs(vdir, _SYS_LOG_REL_CANDS[1])
    root_trace = vdir / ".trace-debug.jsonl"
    if root_trace.is_file() and not _is_link(root_trace):
        trace_files.append(root_trace)

    for tp in trace_files:
        rel = f"vol://{did}/{tp.relative_to(vdir).as_posix()}"
        durs: Dict[str, List[float]] = {"put": [], "gate": [], "status": []}
        red_n = 0
        red_ms = 0.0
        thr_n = 0
        cur_f = 0
        prev: Optional[Tuple[str, str, str, str, str, Any]] = None

        for ln in tp.read_text("utf-8", errors="ignore").splitlines():
            if not ln.strip().startswith("{"):
                continue
            try:
                entry = json.loads(ln)
            except json.JSONDecodeError:
                continue
            cmd = str(entry.get("cmd") or "")
            ok = bool(entry.get("ok"))
            ms = float(entry.get("duration_ms") or 0.0)
            argv = entry.get("argv") or []
            ac = str(entry.get("actor") or "")

            if ok and cmd in durs and ms > 0:
                durs[cmd].append(ms)
            if not ok and entry.get("error_code") != "E_REVIEW_REQUIRED":
                cur_f += 1
            else:
                cur_f = 0
            if cur_f == 3:
                thr_n += 1

            is_redundant = (
                ok
                and prev is not None
                and prev[0] == ac
                and (
                    (
                        cmd == "gate"
                        and prev[1] == "gate"
                        and _flag_val(argv, "--mode") == "check"
                        and prev[2] in ("record-review", "check")
                        and _flag_val(argv, "--id") == prev[3]
                        and _flag_val(argv, "--package") == prev[4]
                    )
                    or (cmd == "status" and prev[1] == "status" and argv == prev[5])
                )
            )
            if is_redundant:
                red_n += 1
                red_ms += ms

            if ok and cmd in ("put", "trash", "ops"):
                prev = None
            elif ok and cmd in ("gate", "status"):
                prev = (
                    ac,
                    cmd,
                    _flag_val(argv, "--mode"),
                    _flag_val(argv, "--id"),
                    _flag_val(argv, "--package"),
                    argv,
                )

        if red_n:
            _add(
                out,
                severity="P2",
                category="trace_call_chain",
                code="FG_EFF_REDUNDANT_GATE_CALL",
                target=did,
                path=rel,
                title=f"检出 {red_n} 次零状态变更冗余门禁/状态重验",
                detail=f"record-review 通过后无写操作紧接重复 gate check 或重复 status，空耗 {red_ms:.0f} ms。",
                remediation="record-review 返回 ok=true 即完成门禁签收，免除紧邻重复 `gate --mode check`。",
            )
        if thr_n:
            _add(
                out,
                severity="P2",
                category="trace_call_chain",
                code="FG_EFF_GUARD_RETRY_THRASH",
                target=did,
                path=rel,
                title=f"检出 {thr_n} 段连续守卫报错盲试风暴",
                detail="同一会话连续 >=3 次触发 GUARD 失败重试，消耗额外上下文与进程开销。",
                remediation="遇到 PARAM_FIX/DELIVERY_GATE 先执行 `describe` 或按 `recovery_argv` 一次修正。",
            )
        breaches = [
            f"{c}(中位 {statistics.median(v):.0f}ms / 峰值 {max(v):.0f}ms, n={len(v)})"
            for c, v in durs.items()
            if v and statistics.median(v) >= (3000 if c == "gate" else 1500)
        ]
        if breaches:
            sev = (
                "P1"
                if any(
                    (c == "put" and statistics.median(durs[c]) >= 2000)
                    or (c == "gate" and statistics.median(durs[c]) >= 5000)
                    for c in durs
                    if durs[c]
                )
                else "P2"
            )
            _add(
                out,
                severity=sev,
                category="trace_call_chain",
                code="FG_EFF_LATENCY_SLO_BREACH",
                target=did,
                path=rel,
                title="单命令实测耗时突破交互式 SLO 预算",
                detail=f"轨迹统计超阈值：{'; '.join(breaches)}。",
                remediation="结合探针作用域裁剪、按包门禁解耦与卷面冷热分层降低单次命令扫描基数。",
            )


def _check_volume_hygiene(
    out: List[Dict[str, Any]],
    vdir: Path,
    did: str,
    *,
    is_single: bool,
    has_hooks: bool,
    check_src: bool,
) -> None:
    tot_f = 0
    tot_b = 0
    bin_b = 0
    tmp_f = 0
    tmp_b = 0
    tmp_sys_lbl = "S10-system"
    slice_ids: Set[str] = set()
    src_cards: List[Tuple[str, Path]] = []

    for root_s, dnames, fnames in os.walk(vdir, topdown=True, followlinks=False):
        dnames[:] = sorted(
            d for d in dnames
            if d not in _SKIP_VOL_PARTS and not _is_link(Path(root_s) / d)
        )
        rp = Path(root_s).relative_to(vdir).parts
        in_sys = ("S10-system" in rp) or ("90-system" in rp)
        for fn in fnames:
            fp = Path(root_s) / fn
            if _is_link(fp):
                continue
            try:
                sz = fp.stat().st_size
            except OSError:
                continue
            tot_f += 1
            tot_b += sz
            if in_sys and "tmp" in rp:
                tmp_f += 1
                tmp_b += sz
                if "90-system" in rp and "S10-system" not in rp:
                    tmp_sys_lbl = "90-system"
            if in_sys and ("assets" in rp or "archives" in rp):
                bin_b += sz
            if (
                check_src
                and fn == "index.json"
                and ({"G03-slices", "21-slices"} & set(rp))
                and "_inactive" not in rp
            ):
                m_s = re.match(r"^(SRC-(?:[0-9]{4,}|[0-9a-f]{6,12}))\b", fp.parent.name)
                if m_s:
                    slice_ids.add(m_s.group(1))
            elif (
                check_src
                and fn.startswith("SRC-")
                and fn.endswith(".md")
                and ({"G02-source", "20-library"} & set(rp))
                and "_inactive" not in rp
                and "97-attic" not in rp
            ):
                src_cards.append(("-".join(fn.split("-", 2)[:2]), fp))

    if tmp_f > 80 or tmp_b > 10 * 1024 * 1024:
        _add(
            out,
            severity="P2",
            category="volume_hygiene",
            code="FG_EFF_TMP_ACCUMULATION",
            target=did,
            path=f"vol://{did}/{tmp_sys_lbl}/tmp",
            title=f"数据卷 {tmp_sys_lbl}/tmp 暂存草稿与溢出文件堆积",
            detail=f"累计残留 {tmp_f} 个临时文件（{tmp_b / (1024 * 1024):.1f} MiB）。",
            remediation=f"执行 `./gewu.command {did} tool workbench gc` 或空间 GC 清理过期草稿台与 spill 缓存。",
        )

    if has_hooks and (tot_f >= 1500 or tot_b >= 80 * 1024 * 1024):
        sev = "P1" if (tot_f >= 3000 or tot_b >= 200 * 1024 * 1024) else "P2"
        _add(
            out,
            severity=sev,
            category="volume_hygiene",
            code="FG_EFF_VOL_HASH_AMPLIFICATION",
            target=did,
            path=f"vol://{did}",
            title="门禁探针防篡改全卷哈希面临大体积二进制放大",
            detail=(
                f"当前活跃卷含 {tot_f} 个文件（{tot_b / (1024 * 1024):.1f} MiB，"
                f"其中 assets/archives 占 {bin_b / (1024 * 1024):.1f} MiB），"
                "每次执行门禁 hook 均触发全卷前后双次哈希扫描。"
            ),
            remediation="归档完结历史课题至冷存储，减少单卷常驻大体积原件与切片数量。",
        )

    if is_single and check_src:
        missing: List[str] = []
        for sid, sfp in src_cards:
            if sid in slice_ids:
                continue
            head = sfp.read_text("utf-8", errors="ignore")[:600]
            m_st = re.search(r'^\s*status\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', head, re.M)
            if m_st is None or m_st.group(1).strip() not in _COLD_STATUSES:
                missing.append(f"{sid}({sfp.relative_to(vdir).as_posix()})")
        if missing:
            _add(
                out,
                severity="P1",
                category="singleton_gate_coupling",
                code="FG_EFF_SINGLETON_GATE_POISONED",
                target=did,
                path=f"vol://{did}",
                title=f"单例域存在 {len(missing)} 张未切片活跃 SRC 卡阻断全局快速路径",
                detail=(
                    f"缺失切片 index.json 的活跃来源卡：{', '.join(missing[:4])}；"
                    "导致所有课题执行包级门禁时全局前置门禁恒失败并回退重算。"
                ),
                remediation="为缺失切片的 SRC 卡补齐切片，或经 `trash` 将废弃来源卡移入 offline/retired。",
            )


def _check_copilot_efficiency(out: List[Dict[str, Any]], ws_root: Path, did: str) -> None:
    """Read-only copilot conversation ledger efficiency probe (idle spin, interrupts/watchdog, implicit corrections)."""
    ldir = ws_root / ".runtime/copilot-ledger"
    if not ldir.is_dir() or _is_link(ldir):
        return
    idle_turns: List[str] = []
    extreme_idle = False
    interrupted_ids: List[str] = []
    wd_kill_ids: List[str] = []
    corr_ids: List[str] = []
    did_l = did.casefold()
    for fp in sorted(ldir.glob("*.jsonl")):
        if not fp.is_file() or _is_link(fp):
            continue
        for ln in fp.read_text("utf-8", errors="ignore").splitlines():
            if not ln.strip().startswith("{"):
                continue
            try:
                obj = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict) or str(obj.get("domain") or "").strip().casefold() != did_l:
                continue
            tid = str(obj.get("turn_id") or "")
            tools = [t for t in (obj.get("tools") or []) if isinstance(t, dict)]
            toks = obj.get("tokens") if isinstance(obj.get("tokens"), dict) else {}
            tot_tok = int(toks.get("input") or 0) + int(toks.get("output") or 0)
            dur_ms = int(obj.get("duration_ms") or 0)
            changed = list(obj.get("changed_files") or []) + list(obj.get("deleted_files") or [])
            has_gw = any(_CP_GW_RE.search(str(t.get("command") or "") + " " + str(t.get("input") or "")) for t in tools)
            if not changed and not has_gw and (len(tools) >= 6 or tot_tok >= 30000 or dur_ms >= 120000):
                idle_turns.append(tid or "turn")
                if len(tools) >= 10:
                    extreme_idle = True
            if bool(obj.get("interrupted")):
                interrupted_ids.append(tid or "turn")
            wd = obj.get("watchdog") if isinstance(obj.get("watchdog"), dict) else {}
            if wd.get("triggered") or wd.get("action") == "kill":
                wd_kill_ids.append(f"{tid}:{wd.get('code') or 'WD'}")
            u_txt = str(obj.get("user_prompt") or "").strip()
            if u_txt and not u_txt.startswith("/") and _CP_CORRECTION_RE.search(u_txt):
                corr_ids.append(tid or "turn")
    if len(idle_turns) >= 2 or extreme_idle:
        _add(
            out,
            severity="P2",
            category="copilot_efficiency",
            code="FG_EFF_COPILOT_IDLE_SPIN",
            target=did,
            path=".runtime/copilot-ledger",
            title=f"检出 {len(idle_turns)} 轮高耗空转副驾对话（无网关写入且无文件产出）",
            detail=f"涉及轮次：{', '.join(idle_turns[:5])}（单轮高频工具探索或高 token/耗时但未产生有效推进）。",
            remediation="精简该域技能导航与 describe 引导，减少 Agent 先盲扫文件再调网关的空转成本。",
        )
    if len(interrupted_ids) >= 3 or len(wd_kill_ids) >= 2:
        _add(
            out,
            severity="P1" if len(wd_kill_ids) >= 2 else "P2",
            category="copilot_efficiency",
            code="FG_EFF_COPILOT_INTERRUPT_CLUSTER",
            target=did,
            path=".runtime/copilot-ledger",
            title=f"检出副驾高频中断或 Watchdog 熔断簇（打断={len(interrupted_ids)}，熔断={len(wd_kill_ids)}）",
            detail=f"打断样本：{', '.join(interrupted_ids[:4]) or '无'}；熔断样本：{', '.join(wd_kill_ids[:4]) or '无'}。",
            remediation="运行 `forge optimize --target " + did + "` 汇总打断/熔断轮次，收紧技能边界与门禁提示。",
        )
    if len(corr_ids) >= 3:
        _add(
            out,
            severity="P2",
            category="copilot_efficiency",
            code="FG_EFF_COPILOT_CORRECTION_FRICTION",
            target=did,
            path=".runtime/copilot-ledger",
            title=f"检出 {len(corr_ids)} 轮用户口头纠偏/返工信号",
            detail=f"样本轮次：{', '.join(corr_ids[:5])}（用户在对话中多次要求重做或纠正方向）。",
            remediation="通过 `forge optimize --target " + did + "` 将高频纠偏沉淀至 usecases 避坑路书与技能规则。",
        )


def run_domain_efficiency_checks(
    dom_dir: Path,
    did: str,
    *,
    vol_dir: Optional[Path] = None,
    include_volume: bool = True,
    ws_root: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Run static + optional trace/volume/copilot efficiency checks for a single domain."""
    out, is_single, has_hooks, has_src_dep = check_domain_static_efficiency(dom_dir, did)
    if include_volume and vol_dir is not None and vol_dir.is_dir() and not _is_link(vol_dir):
        _check_traces(out, vol_dir, did)
        _check_volume_hygiene(
            out,
            vol_dir,
            did,
            is_single=is_single,
            has_hooks=has_hooks,
            check_src=has_src_dep,
        )
    eff_ws = ws_root if ws_root is not None else dom_dir.parent
    if include_volume and eff_ws.is_dir() and not _is_link(eff_ws):
        _check_copilot_efficiency(out, eff_ws, did)
    return out
