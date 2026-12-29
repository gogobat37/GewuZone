#!/usr/bin/env python3
# gewu-budget: std-ops
"""Per-domain Interactive Trial Walkthrough driver (plan | start | savepoint | queue | answer) synced with trace-debug.jsonl & cockpit.html."""
from __future__ import annotations
import argparse, contextlib, json, os, re, shutil, subprocess, sys, tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple
_REDACT_RE, _BAD_TOK_RE = re.compile(r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var/folders|tmp|opt|etc|Volumes|mnt|data)/[^\s\"'<>|]+|(?:[A-Za-z]:\\|\\\\[^\\/\s]+\\)[^\s\"'<>|]+"), re.compile(r'[\\/:*?"<>|\x00-\x1f\s]')
_mk_opts, _now_iso, _clean = (lambda rows: [{"key": k, "label": l, "target": t, "is_other": k == "E"} for k, l, t in rows]), (lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")), (lambda s: _REDACT_RE.sub("<redacted-path>", str(s or "")))
_TERM_OPTS = _mk_opts((("A", "满意通过：内容深度、结构与交付质量符合预期", "none"), ("B", "终稿表达或排版欠佳：上游素材够用，但合成写法或格式不对", "skills_and_rubric_terminal"), ("C", "上游根基缺失：源头漏采字段或中游门禁放过了单薄卡片", "upstream_schema_and_gate"), ("D", "分支或边界漏覆盖：缺少反例、异常流或特定场景分支", "gates_and_dicts"), ("E", "其他建议（补充具体修改方向）", "custom_mof")))
_MID_OPTS = _mk_opts((("A", "合格放行：拆卡粒度与准确性达标", "none"), ("B", "颗粒度或字段偏差：拆得太碎或太粗，或缺少关键属性", "schema_meta_and_skill"), ("C", "把关过松：存在臆造、缺证据或未达标内容混过盲审", "rubric_and_hook"), ("D", "流程过重：当前步骤冗余凑格式，需简化约束提速", "simplify_transitions_and_gates"), ("E", "其他建议（补充具体修改方向）", "custom_mof")))
def _awrite(p: Path, txt: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".gw-dg-", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(txt.replace("\r\n", "\n").encode("utf-8"))
            fp.flush()
            os.fsync(fp.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, p)
    except BaseException:
        (os.unlink(tmp) if os.path.exists(tmp) else None)
        raise
@contextlib.contextmanager
def _flock(lp: Path) -> Iterator[None]:
    if lp.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: 锁文件禁止符号链接")
    lp.parent.mkdir(parents=True, exist_ok=True)
    with lp.open("a+b") as fp:
        if os.name == "nt":
            import msvcrt
            lk = lambda a: (fp.seek(0), msvcrt.locking(fp.fileno(), a, 1))
            lk(msvcrt.LK_LOCK)
            rel = lambda: lk(msvcrt.LK_UNLCK)
        else:
            import fcntl
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX)
            rel = lambda: fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
        try: yield
        finally: rel()
def _parse_contract(dom_dir: Path) -> Dict[str, Any]:
    rd, pk = (lambda rel: (dom_dir / rel).read_text("utf-8-sig") if (dom_dir / rel).is_file() else ""), (lambda s, k, d: str((re.search(rf'^\s*{k}:\s*["\']?([A-Za-z0-9_-]+)', s, re.M) or [None, d])[1]))
    pkr = lambda s, k, d: d if ("\\" in (v := ((m.group(1).strip().strip("/") if (m := re.search(rf'^\s*{k}\s*:\s*["\']?([^"\'#\r\n]+)["\']?\s*$', s, re.M)) else d) or d)) or ":" in v or any(not p or p in (".", "..") or p.startswith(".") for p in v.split("/"))) else v
    dmd, lay, gtxt = rd("DOMAIN.md"), rd("schema/layout.yaml"), rd("schema/gates.yaml")
    gates: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    branches: List[str] = []
    for raw in gtxt.splitlines():
        if m_id := re.match(r'^\s*-\s*id:\s*["\']?([A-Za-z0-9_-]+)', raw):
            cur = {"id": m_id.group(1), "name": m_id.group(1), "req_objs": [], "signoff": False, "has_cond": False}
            gates.append(cur)
            continue
        if cur is None: continue
        if m_nm := re.match(r'^\s*name:\s*["\']?([^"\'#\r\n]+)', raw): cur["name"] = m_nm.group(1).strip()
        elif m_ro := re.match(r'^\s*(?:required_objects|target_types):\s*\[([^\]]*)\]', raw): cur["req_objs"] = list(dict.fromkeys([*cur["req_objs"], *[x.strip().strip("\"'") for x in m_ro.group(1).split(",") if x.strip()]]))
        cur["signoff"] = cur["signoff"] or bool(re.match(r'^\s*human_signoff_required:\s*true\b', raw, re.I))
        cur["has_cond"] = cur["has_cond"] or ("conditional_checks:" in raw)
        [branches.append(bm.group(1)) for bm in re.finditer(r'==\s*\\?["\']([A-Za-z0-9_-]{2,32})\\?["\']', raw) if bm.group(1) not in branches]
    zk = lambda kind, d: m.group(1).strip().strip("/") if (m := (re.search(rf'^  ([A-Za-z0-9_./-]+):\s*\{{[^}}\n]*\bkind:\s*["\']?{kind}["\']?', lay, re.M) or re.search(rf'^  ([A-Za-z0-9_./-]+):\s*\n(?:    [^\n]*\n)*?    kind:\s*["\']?{kind}["\']?\s*$', lay, re.M))) else d
    return {"domain_id": pk(dmd, "domain_id", dom_dir.name), "cli_alias": pk(dmd, "cli_alias", dom_dir.name.lower()), "scope_mode": pk(lay, "scope_mode", "scoped_instance"), "index_dir": zk("projection", pkr(lay, "index_dir", "00-index")), "staging_dir": zk("staging", "00-dropzone"), "exports_dir": zk("output", pkr(lay, "exports_dir", "60-exports")), "system_dir": pkr(lay, "system_dir", "90-system"), "gates": gates, "branches": branches}
def _resolve_scope_dir(dom_dir: Path, meta: Dict[str, Any], raw_scope: str) -> Tuple[Path, str]:
    sc = str(raw_scope or ("default" if meta["scope_mode"] == "singleton" else "")).strip()
    if sc.startswith("vol://"):
        mv = re.match(r"^vol://([A-Za-z0-9_-]+)/([^/\\?#\s]+)/*$", sc)
        if not mv or mv.group(1).casefold() not in {meta["domain_id"].casefold(), meta["cli_alias"].casefold(), dom_dir.name.casefold()}: raise ValueError(f"E_INVALID_SCOPE: 非法或不匹配的逻辑卷地址 {raw_scope!r}")
        sc = mv.group(2)
    if not sc or len(sc) > 80 or sc.startswith((".", "_")) or ".." in sc or _BAD_TOK_RE.search(sc): raise ValueError(f"E_INVALID_SCOPE: 非法作用域 {raw_scope!r}")
    ws, emap = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or dom_dir.parent).resolve(), os.environ.get("GEWU_VOLUME_MAP", "").strip()
    cf, rt, vb = ws / ".runtime/volumes-config.json", ws / ".runtime", None
    if emap:
        try: mp = json.loads(emap)
        except json.JSONDecodeError as exc: raise ValueError(f"E_VOLUMES_CONFIG_CORRUPT: {exc}") from exc
        if not isinstance(mp, dict) or ((hk := next((k for k in (meta["domain_id"], "*") if k and k in mp), "")) and (not isinstance(mp[hk], str) or not mp[hk].strip())): raise ValueError("E_VOLUMES_CONFIG_CORRUPT: GEWU_VOLUME_MAP 结构或路径非法")
        if hk: vb = Path(mp[hk].strip()) if Path(mp[hk].strip()).is_absolute() else (ws / mp[hk].strip())
    if vb is None and ((rt.exists() and rt.is_symlink()) or cf.is_symlink()): raise ValueError("E_SYMLINK_REFUSED: volumes-config.json 禁止符号链接")
    if vb is None and cf.exists():
        try: obj = json.loads(cf.read_text("utf-8")) if cf.is_file() else None
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc: raise ValueError(f"E_VOLUMES_CONFIG_CORRUPT: {exc}") from exc
        if not isinstance(obj, dict) or ("volumes_dir" in obj and obj["volumes_dir"] is not None and not isinstance(obj["volumes_dir"], str)): raise ValueError("E_VOLUMES_CONFIG_CORRUPT: volumes-config.json 结构非法")
        if vd := str(obj.get("volumes_dir") or "").strip(): vb = Path(vd) if Path(vd).is_absolute() else (ws / vd)
    vb = ws / "volumes" if vb is None else vb
    dvol = vb.resolve() / f"{meta['domain_id']}-data"
    sroot = dvol if meta["scope_mode"] == "singleton" else (dvol / sc)
    if (vb.exists() and vb.is_symlink()) or dvol.is_symlink() or sroot.is_symlink() or (meta["scope_mode"] != "singleton" and sroot.resolve().parent != dvol.resolve()): raise ValueError("E_SYMLINK_REFUSED: 数据卷禁止符号链接或越界")
    return sroot, sc
def plan_diag(meta: Dict[str, Any], paths_csv: str = "", segment: str = "", ckpts_csv: str = "") -> Dict[str, Any]:
    gorder, gmap = ([g["id"] for g in meta["gates"]] or ["G1"]), {g["id"]: g for g in meta["gates"]}
    paths = [x.strip() for x in paths_csv.split(",") if x.strip()] if paths_csv else (meta["branches"] if len(meta["branches"]) >= 2 else ["default", *meta["branches"]])
    pts = [x.strip() for x in re.split(r"\.\.|:|->", segment) if x.strip()] if segment else []
    fg, ug = (pts[0], pts[-1]) if pts else (gorder[0], gorder[-1])
    if fg not in gorder or ug not in gorder or gorder.index(fg) > gorder.index(ug): raise ValueError(f"E_INVALID_SEGMENT: 非法门禁路段 '{segment}'（可选：{','.join(gorder)}）")
    seg_gates, up_sp = gorder[gorder.index(fg) : gorder.index(ug) + 1], (gorder[gorder.index(fg) - 1] if gorder.index(fg) > 0 else "")
    cks = [x.strip() for x in ckpts_csv.split(",") if x.strip()] if ckpts_csv else [g for g in seg_gates[:-1] if (gmap.get(g) or {}).get("signoff") or (gmap.get(g) or {}).get("has_cond")]
    if any(c not in seg_gates for c in cks): raise ValueError(f"E_INVALID_CHECKPOINT: 评估点须位于当前路段 {seg_gates} 内")
    return {"domain_id": meta["domain_id"], "cli_alias": meta["cli_alias"], "gate_order": gorder, "paths": list(dict.fromkeys(paths)), "segment": {"from_gate": fg, "until_gate": ug, "gates": seg_gates, "upstream_savepoint": up_sp, "label": f"{fg}->{ug}"}, "checkpoints": (cks if ug in cks else [*cks, ug])}
def _copy_savepoint(src_root: Path, dst_root: Path, meta: Any, *, is_restore: bool) -> List[str]:
    _wp = lambda p: Path(("\\\\?\\UNC\\" + os.path.abspath(str(p))[2:]) if os.path.abspath(str(p)).startswith("\\\\") else ("\\\\?\\" + os.path.abspath(str(p)))) if (os.name == "nt" and not str(p).startswith("\\\\?\\")) else p
    sdir = meta["system_dir"] if isinstance(meta, dict) else str(meta or "90-system")
    sdir_top = sdir.split("/")[0]
    skip_top, copied, backed, placed, rb_ok = {".git", ".obsidian", "_rehearsals", "_shadows", (meta.get("staging_dir", "00-dropzone") if isinstance(meta, dict) else "00-dropzone").split("/")[0], (meta.get("exports_dir", "60-exports") if isinstance(meta, dict) else "60-exports").split("/")[0], sdir_top}, [], [], [], True
    with _flock((dst_root if is_restore else src_root) / sdir / "tmp/.kernel.lock"):
        stg_p = (dst_root / sdir / "tmp") if is_restore else dst_root.parent
        stg_p.mkdir(parents=True, exist_ok=True)
        stg, bak = Path(tempfile.mkdtemp(prefix=".sp-stg-", dir=str(stg_p))), Path(tempfile.mkdtemp(prefix=".sp-bak-", dir=str(stg_p)))
        def _mv(src: Path, dst: Path, log: List[Any], rec: Any) -> None:
            _wp(dst.parent).mkdir(parents=True, exist_ok=True)
            _wp(src).rename(_wp(dst))
            log.append(rec)
        try:
            for p in (sorted(src_root.iterdir()) if src_root.is_dir() else []):
                if p.name not in skip_top and not p.name.startswith(".") and not p.is_symlink():
                    (shutil.copytree(_wp(p), _wp(stg / p.name)) if p.is_dir() else shutil.copy2(_wp(p), _wp(stg / p.name)))
                    copied.append(p.name)
            for sub in ("state", "decisions", "assets"):
                if (sp := src_root / sdir / sub).is_dir() and not sp.is_symlink():
                    _wp(stg / sdir).mkdir(parents=True, exist_ok=True)
                    shutil.copytree(_wp(sp), _wp(stg / sdir / sub))
                    copied.append(f"{sdir}/{sub}")
            if is_restore:
                dst_root.mkdir(parents=True, exist_ok=True)
                b_cands = [(p, bak / p.name) for p in list(dst_root.iterdir()) if p.name not in skip_top and not p.name.startswith(".") and (p.is_dir() or (stg / p.name).exists()) and (not p.is_symlink() or (stg / p.name).exists())] + [(dst_root / sdir / sub, bak / sdir / sub) for sub in ("state", "decisions", "assets") if ((dst_root / sdir / sub).exists() or (dst_root / sdir / sub).is_symlink()) and (sub != "assets" or (stg / sdir / sub).exists())]
                if any(lp.is_symlink() for lp, _ in b_cands): raise ValueError("E_SYMLINK_REFUSED: 恢复目标禁止符号链接")
                [_mv(lp, bp, backed, (lp, bp)) for lp, bp in b_cands]
                [_mv(sp, lp, placed, lp) for sp, lp in ([(p, dst_root / p.name) for p in sorted(stg.iterdir()) if p.name != sdir_top] + [(stg / sdir / sub, dst_root / sdir / sub) for sub in ("state", "decisions", "assets") if (stg / sdir / sub).exists()])]
            else:
                if dst_root.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: 存档目标禁止符号链接")
                dst_root.exists() and _mv(dst_root, bak / dst_root.name, backed, (dst_root, bak / dst_root.name))
                _mv(stg, dst_root, placed, dst_root)
        except BaseException:
            [(_wp(lp).unlink(missing_ok=True) if (lp.is_symlink() or _wp(lp).is_file()) else shutil.rmtree(_wp(lp), ignore_errors=True)) for lp in reversed(placed)]
            for lp, bp in reversed(backed):
                try: (_wp(lp.parent).mkdir(parents=True, exist_ok=True) or _wp(bp).rename(_wp(lp))) if (_wp(bp).exists() and not _wp(lp).exists()) else None
                except BaseException: rb_ok = False
            raise
        finally:
            (shutil.rmtree(_wp(stg), ignore_errors=True) if _wp(stg).exists() else None)
            (shutil.rmtree(_wp(bak), ignore_errors=True) if (rb_ok and _wp(bak).exists()) else None)
    return copied
def _call_kernel(dom_dir: Path, args: List[str], rel: str = "runtime/kernel/cli.py") -> Dict[str, Any]:
    if not (tp := (dom_dir / rel) if (dom_dir / rel).is_file() else ((Path(__file__).resolve().parent / Path(rel).name) if rel.startswith("tools/") else (dom_dir / rel))).is_file() or tp.is_symlink(): return {}
    env = {**{k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "DYLD_", "LD_"))}, "GEWU_CARTRIDGE_PATH": os.environ.get("GEWU_CARTRIDGE_PATH", str(dom_dir)), "GEWU_WORKSPACE_ROOT": os.environ.get("GEWU_WORKSPACE_ROOT", str(dom_dir.parent))}
    p = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", str(tp), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=30, check=False)
    return json.loads(p.stdout) if (p.stdout or "").strip().startswith("{") else {}
def build_queue(dom_dir: Path, meta: Dict[str, Any], sroot: Path, scope: str, ckpt_arg: str = "", path_arg: str = "") -> Dict[str, Any]:
    sdir = meta["system_dir"]
    _call_kernel(dom_dir, ["ops", "--scope", scope, "--mode", "cockpit", "--port", "-1"])
    pl_f, dl_f, tr_f, fb_f = sroot / sdir / "tmp/diag-plan.json", sroot / sdir / "tmp/stage-delta.json", sroot / sdir / "logs/trace-debug.jsonl", sroot / sdir / "logs/diag-feedback.jsonl"
    plan, delta = (json.loads(pl_f.read_text("utf-8")) if pl_f.is_file() else plan_diag(meta)), (json.loads(dl_f.read_text("utf-8-sig")) if dl_f.is_file() else {"cards": [], "edges": [], "gates": []})
    gorder = plan["gate_order"]
    ckpt = ckpt_arg or (plan["checkpoints"][-1] if plan.get("checkpoints") else gorder[-1])
    cur_pid = path_arg or str(plan.get("path_id") or "default")
    is_term = (ckpt == gorder[-1])
    pf_c, gf_c, rv_c, ec_map, fcards = 0, 0, 0, {}, {}
    for ln in (tr_f.read_text("utf-8", errors="replace").splitlines() if (tr_f.is_file() and not tr_f.is_symlink()) else []):
        if ln.strip() and not (e := json.loads(ln)).get("ok") and e.get("error_code") not in ("", "E_REVIEW_REQUIRED", "E_HUMAN_SIGNOFF_REQUIRED"):
            ec = str(e.get("error_code") or "E_ERR")
            ec_map[ec] = ec_map.get(ec, 0) + 1
            pf_c += int(e.get("guard") == "GUARD: PARAM_FIX")
            gf_c += int(e.get("guard") == "DELIVERY_GATE")
            rv_c += int(ec in ("E_BLIND_REVIEW_REVISE", "E_REVIEW_ESCALATED_3_ROUNDS"))
            for bid in (e.get("blame_ids") or []): fcards.setdefault(str(bid), {"blamed_count": 0, "revise_count": 0, "notes": []})["blamed_count"] += 1
    for rf in (sorted((sroot / sdir / "state/reviews").glob("*.json")) if (sroot / sdir / "state/reviews").is_dir() else []):
        for cid, vd in ((json.loads(rf.read_text("utf-8")).get("verdicts") or {}).items()):
            if str((vd.get("verdict") if isinstance(vd, dict) else vd) or "").lower() == "revise":
                fc = fcards.setdefault(str(cid), {"blamed_count": 0, "revise_count": 0, "notes": []})
                fc["revise_count"] += 1
                (fc["notes"].append(_clean(str(vd["note"]))[:120]) if isinstance(vd, dict) and vd.get("note") else None)
    ans_map = {(str(r.get("path_id") or "default"), str(r.get("checkpoint") or ""), str(r.get("item_id") or "")): r for ln in (fb_f.read_text("utf-8", errors="replace").splitlines() if (fb_f.is_file() and not fb_f.is_symlink()) else []) if ln.strip() for r in [json.loads(ln)]}
    up_map: Dict[str, List[str]] = {}
    [up_map.setdefault(str(ed["to"]), []).append(str(ed["from"])) for ed in (delta.get("edges") or [])]
    def _ancs(cid: str) -> List[str]:
        out, q, seen = [], list(up_map.get(cid) or []), {cid}
        [((u := q.pop(0)) not in seen and (seen.add(u) or out.append(u) or q.extend(up_map.get(u) or []))) for _ in iter(lambda: bool(q), False)]
        return out
    excl_px, g_objs, cmeta = (f"{sdir}/", f"{meta['staging_dir']}/", f"{meta['index_dir']}/", f"{meta['exports_dir']}/"), set(next((g["req_objs"] for g in meta["gates"] if g["id"] == ckpt), [])), {}
    for mp in (sorted(sroot.rglob("*.md")) if sroot.is_dir() else []):
        if (rp := mp.relative_to(sroot).as_posix()).startswith(excl_px) or "/_inactive/" in f"/{rp}" or mp.is_symlink(): continue
        txt = mp.read_text("utf-8", errors="ignore").replace("\r\n", "\n")
        fm_m = re.search(r'^id:\s*["\']?([A-Za-z0-9_-]+)', txt[:600], re.M)
        cmeta[fm_m.group(1) if fm_m else ("-".join(mp.stem.split("-")[:2]) if "-" in mp.stem else mp.stem)] = (rp, _clean(re.sub(r"\s+", " ", (txt.split("\n---\n", 1)[1] if txt.startswith("---\n") and "\n---\n" in txt else txt)).strip())[:220])
    act_c = [c for c in (delta.get("cards") or []) if str(c.get("status") or "") not in ("offline", "retired", "archived")]
    ranked, items = sorted(act_c, key=lambda c: (-int(c["object_type"] in g_objs), -int(c["id"] in fcards), -int(c.get("open_questions") or 0), -int(bool(c.get("stale"))), str(c["id"]))), []
    for c in ranked[:6]:
        cid, ancs, fc = str(c["id"]), _ancs(str(c["id"])), (fcards.get(str(c["id"])) or {})
        f_ancs, iid = [a for a in ancs if a in fcards], f"{ckpt}-{c['id']}"
        rel_p, exc_t = cmeta.get(cid, ("", ""))
        sigs = [s for s in ("终点交付核心产物" if (is_term and (not g_objs or c["object_type"] in g_objs)) else "", (f"曾触发盲审打回：{fc['notes'][-1]}" if fc.get("notes") else (f"曾触发规则或参数拦截 {fc['blamed_count']} 次" if fc.get("blamed_count") else "")), (f"含 {c['open_questions']} 项待决疑问" if c.get("open_questions") else ""), (f"上游关联卡片 {', '.join(f_ancs[:2])} 曾发生返修摩擦" if f_ancs else "")) if s]
        items.append({"item_id": iid, "checkpoint": ckpt, "is_terminal": is_term, "card_id": cid, "object_type": c["object_type"], "title": c["title"], "status": c["status"], "rel_path": rel_p, "ancestors": ancs, "friction_ancestors": f_ancs, "signals": sigs or [f"评估点 {ckpt} 关键抽样卡"], "excerpt": exc_t, "options": (_TERM_OPTS if is_term else _MID_OPTS), "answered": ans_map.get((cur_pid, ckpt, iid))})
    dq = {"enabled": True, "domain_id": meta["domain_id"], "scope": scope, "path_id": cur_pid, "segment": plan["segment"], "checkpoints": plan["checkpoints"], "current_checkpoint": ckpt, "gates": list(delta.get("gates") or []), "card_paths": {k: v[0] for k, v in cmeta.items()}, "card_excerpts": {k: v[1] for k, v in cmeta.items()}, "summary_metrics": {"param_fix_count": pf_c, "gate_fail_count": gf_c, "blind_revise_count": rv_c, "error_codes": ec_map}, "friction_cards": fcards, "answered_count": sum(1 for x in items if x.get("answered")), "items": items, "updated_at": _now_iso()}
    if str(os.environ.get("GEWU_MOUNT_MODE") or "rw").strip().lower() != "ro":
        _awrite(sroot / sdir / "tmp/diag-queue.json", json.dumps(dq, ensure_ascii=False, indent=2) + "\n")
        _call_kernel(dom_dir, ["ops", "--scope", scope, "--mode", "cockpit", "--port", "-1"])
        _call_kernel(dom_dir, ["render", "--scope-root", str(sroot), "--system-dir", sdir], "tools/cockpit_stage.py")
    return dq
def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Gewu per-domain interactive trial walkthrough driver")
    ap.add_argument("--domain-dir", default="")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for nm, opts in (("plan", (("--paths", ""), ("--segment", ""), ("--checkpoints", ""))), ("start", (("--paths", ""), ("--segment", ""), ("--checkpoints", ""), ("--path-id", "default"), ("--restore-from-scope", ""), ("--actor", "DiagRunner"))), ("savepoint", (("--from-scope", ""),)), ("queue", (("--checkpoint", ""), ("--path-id", ""))), ("answer", (("--note", ""), ("--by", "User"), ("--target-hint", ""), ("--checkpoint", ""), ("--path-id", "")))):
        p = sub.add_parser(nm)
        p.add_argument("--domain-dir", dest="sub_domain_dir", default="")
        p.add_argument("--scope", default="")
        [p.add_argument(k, default=v) for k, v in opts]
        (p.add_argument("--gate", required=True), p.add_argument("--restore", action="store_true")) if nm == "savepoint" else ((p.add_argument("--item-id", required=True), p.add_argument("--choice", required=True), p.add_argument("--allow-step", action="store_true")) if nm == "answer" else None)
    args = ap.parse_args(argv)
    dd = args.sub_domain_dir or args.domain_dir or os.environ.get("GEWU_CARTRIDGE_PATH") or ""
    dom_dir = Path(dd).resolve() if dd else Path(__file__).resolve().parents[1]
    try:
        meta = _parse_contract(dom_dir)
        if args.cmd == "plan": out = plan_diag(meta, args.paths, args.segment, args.checkpoints)
        elif str(os.environ.get("GEWU_MOUNT_MODE") or "rw").strip().lower() == "ro": raise ValueError("E_READONLY_MOUNT: 只读挂载下禁止写入诊断状态")
        else:
            sroot, sc = _resolve_scope_dir(dom_dir, meta, args.scope)
            sdir = meta["system_dir"]
            if args.cmd == "start":
                pl = {**plan_diag(meta, args.paths, args.segment, args.checkpoints), "path_id": args.path_id, "scope": sc, "started_at": _now_iso()}
                _call_kernel(dom_dir, ["ops", "--scope", sc, "--mode", "debug-trace", "--level", "debug", "--max-entries", "5000", "--actor", args.actor])
                up = pl["segment"]["upstream_savepoint"]
                src_sr = _resolve_scope_dir(dom_dir, meta, args.restore_from_scope)[0] if (up and args.restore_from_scope) else sroot
                restored = _copy_savepoint(src_sr / sdir / "tmp/savepoints" / up, sroot, meta, is_restore=True) if (up and (src_sr / sdir / "tmp/savepoints" / up).is_dir()) else []
                _awrite(sroot / sdir / "tmp/diag-plan.json", json.dumps(pl, ensure_ascii=False, indent=2) + "\n")
                out = {**pl, "debug_trace_enabled": True, "restored_from_savepoint": up if restored else "", "restored_entries": restored}
            elif args.cmd == "savepoint":
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", (gid := str(args.gate).strip())): raise ValueError("E_INVALID_GATE: 非法门禁编号")
                sp_dir = (_resolve_scope_dir(dom_dir, meta, args.from_scope)[0] if args.from_scope else sroot) / sdir / "tmp/savepoints" / gid
                if args.restore and not sp_dir.is_dir(): raise ValueError(f"E_SAVEPOINT_MISSING: 未找到门禁存档点 {gid}")
                out = {"scope": sc, "gate": gid, "action": "restore" if args.restore else "save", "entries": _copy_savepoint(sp_dir, sroot, meta, is_restore=True) if args.restore else _copy_savepoint(sroot, sp_dir, meta, is_restore=False)}
            elif args.cmd == "queue": out = build_queue(dom_dir, meta, sroot, sc, args.checkpoint, args.path_id)
            else:
                (not (sroot / sdir / "tmp/diag-queue.json").is_file()) and build_queue(dom_dir, meta, sroot, sc)
                ch, iid, note, dq0 = str(args.choice).strip().upper(), str(args.item_id).strip(), _clean(args.note).strip(), json.loads((sroot / sdir / "tmp/diag-queue.json").read_text("utf-8"))
                hit = next((it for it in (dq0.get("items") or []) if str(it.get("item_id")) == iid), None)
                if hit is None and not args.allow_step: raise ValueError(f"E_ITEM_NOT_FOUND: 未找到评估项 '{iid}'")
                if hit is None:
                    ck_fb = str(args.checkpoint or dq0.get("current_checkpoint") or (meta["gates"][-1]["id"] if meta["gates"] else "G1"))
                    hit = {"item_id": iid, "card_id": iid, "object_type": "step", "checkpoint": ck_fb, "ancestors": [], "options": (_TERM_OPTS if ck_fb == (meta["gates"][-1]["id"] if meta["gates"] else ck_fb) else _MID_OPTS)}
                if (opt := next((o for o in (hit.get("options") or []) if o["key"] == ch), None)) is None: raise ValueError(f"E_INVALID_CHOICE: 非法选项 '{ch}'")
                if opt.get("is_other") and not note: raise ValueError("E_NOTE_REQUIRED: 选择 E（其他建议）时须通过 --note 提供具体建议")
                ent, ff = {"ts": _now_iso(), "item_id": iid, "card_id": hit["card_id"], "object_type": hit["object_type"], "checkpoint": hit["checkpoint"], "path_id": str(args.path_id or dq0.get("path_id") or "default"), "ancestors": hit["ancestors"], "choice": ch, "choice_label": opt["label"], "target": (_clean(args.target_hint).strip() or opt["target"]), "is_other": bool(opt.get("is_other")), "note": note, "by": _clean(args.by).strip() or "User"}, sroot / sdir / "logs/diag-feedback.jsonl"
                with _flock(ff.parent / ".diag-feedback.lock"):
                    if ff.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: diag-feedback.jsonl 禁止符号链接")
                    _awrite(ff, (((old := ff.read_text("utf-8", errors="replace")).rstrip("\n") + "\n") if (ff.is_file() and old.strip()) else "") + json.dumps(ent, ensure_ascii=False) + "\n")
                dq1 = build_queue(dom_dir, meta, sroot, sc, hit["checkpoint"], dq0.get("path_id", ""))
                nxt = next((x for x in dq1["items"] if not x.get("answered")), None)
                out = {"recorded": ent, "answered_count": dq1["answered_count"], "total_items": len(dq1["items"]), "all_reviewed": nxt is None, "next_item": nxt}
        sys.stdout.write(json.dumps({"ok": True, "data": out}, ensure_ascii=False, indent=2) + "\n")
        return 0
    except Exception as exc:  # noqa: BLE001
        msg = _clean(str(exc))
        ec = msg.split(":", 1)[0].strip() if msg.startswith("E_") and ":" in msg else "E_DIAG_ERROR"
        sys.stdout.write(json.dumps({"ok": False, "error_code": ec, "error": msg}, ensure_ascii=False) + "\n")
        return 2
if __name__ == "__main__": raise SystemExit(main())
