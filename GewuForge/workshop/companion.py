"""GewuForge companion subsystem: semantic workflow recording, multi-episode generalization & declarative synthesis (kernel-10).

Resides ONLY in GewuForge/workshop/companion.py (never in substrate/kernel/), preserving sealed microkernel zero-bloat invariants.
"""
from __future__ import annotations
import json, os, re, secrets, shutil, subprocess, sys
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from kernel.cli import resolve_volume_and_scope
from kernel.codec import COMMON_TRACE_ORDER, KERNEL_MANAGED_ORDER, CodecError, parse_card_markdown, sha256_16
from kernel.expr import ExprError, compile_and_check_starlark
from kernel.gates import GateEngine
from kernel.schema import load_and_lint_domain, parse_yaml_text
from kernel.store import IDStore, KernelError, assert_within_fence, atomic_write_text, utc_now_iso

_EPISODE_ID_RE = re.compile(r"^EP-[A-Za-z0-9_-]{1,24}$")
_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_VALID_KINDS = frozenset({"input", "step", "checkpoint", "correction", "artifact", "capability_gap"})
_VALID_ROLES = frozenset({"primary", "package", "constraint"})
_VALID_RULE_KINDS = frozenset({"citation", "required_field", "section_must", "forbid_pattern", "style_rubric"})
_RESERVED_CARD_FIELDS = frozenset(KERNEL_MANAGED_ORDER) | frozenset(COMMON_TRACE_ORDER) | frozenset({
    "id", "object_type", "scope", "status", "title", "body_sha256", "upstream_snapshots",
    "frozen_by_package", "review_round", "updated_at", "open_questions", "decisions",
    "created_by", "updated_by", "sidecar_shas", "prior_active_status", "offline_note",
})
_HOST_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var/folders|tmp|opt|etc|Volumes|mnt|data)/[^\s\"'<>|]+"
    r"|(?:[A-Za-z]:\\|\\\\[^\\/\s]+\\)[^\s\"'<>|]+"
)
_COMP_SUBMODES = frozenset({"start", "record", "status", "answer", "synthesize", "crystallize"})
_COMP_BOOL_FLAGS = frozenset({
    "--signoff", "--accepted", "--evolve", "--allow-pending", "--prepare-questions",
    "--overwrite", "--run-trial", "-h", "--help",
})


def is_companion_readonly_argv(argv: Sequence[str]) -> bool:
    sub = ""
    i = 0
    while i < len(argv):
        tok = str(argv[i])
        if tok in ("-h", "--help"):
            return True
        if tok in _COMP_BOOL_FLAGS:
            i += 1
            continue
        if tok == "--mode" and i + 1 < len(argv):
            sub = str(argv[i + 1]).strip().lower()
            i += 2
            continue
        if tok.startswith("--mode="):
            sub = tok.split("=", 1)[1].strip().lower()
            i += 1
            continue
        if tok.startswith("--"):
            i += 1 if "=" in tok else 2
            continue
        if not sub:
            sub = tok.strip().lower()
        i += 1
    return sub == "status"


def _parse_companion_argv(argv: Sequence[str]) -> Tuple[str, Dict[str, Any]]:
    allowed = {
        "--mode", "--target", "--alias", "--title", "--scope", "--rehearsal", "--mount-mode", "--actor", "--trace",
        "--episode", "--branch", "--episode-title", "--scope-prefix", "--id-mode",
        "--kind", "--stage", "--summary", "--modalities", "--source-file", "--object-hint",
        "--role", "--fields", "--rule-kind", "--must-contain", "--forbid-words", "--before", "--after",
        "--signoff", "--branch-key", "--accepted", "--artifact-file", "--body-file", "--bucket",
        "--tool-hint", "--io-mode", "--batch",
        "--question-id", "--choice", "--note", "--by",
        "--sandbox", "--overwrite", "--evolve", "--from-sandbox", "--allow-pending", "--prepare-questions",
        "--trial", "--run-trial", "--segment", "--paths", "--checkpoints",
        "-h", "--help",
    }
    opts: Dict[str, Any] = {}
    pos: List[str] = []
    i = 0
    while i < len(argv):
        tok = str(argv[i])
        if not tok.startswith("-"):
            pos.append(tok)
            i += 1
            continue
        flag, val, has_val = (tok.split("=", 1)[0], tok.split("=", 1)[1], True) if ("=" in tok and tok.startswith("--")) else (tok, "", False)
        if flag not in allowed:
            raise KernelError("E_UNKNOWN_FLAG", f"未知伴游参数 '{flag}'", recovery=["forge", "companion", "--help"])
        key = flag.lstrip("-").replace("-", "_")
        if flag in _COMP_BOOL_FLAGS:
            opts[key] = (val.strip().lower() not in ("0", "false", "no", "off")) if has_val else True
            i += 1
            continue
        if has_val:
            opts[key] = val
            i += 1
        else:
            if i + 1 >= len(argv):
                raise KernelError("E_MISSING_FLAG_VALUE", f"参数 '{flag}' 缺少取值")
            opts[key] = str(argv[i + 1])
            i += 2
    if opts.get("help") or opts.get("h"):
        return "help", {"allowed_flags": sorted(allowed)}
    sub = str(opts.get("mode") or (pos[0] if pos else "")).strip().lower()
    if pos and opts.get("mode") and pos[0].strip().lower() != str(opts["mode"]).strip().lower():
        raise KernelError("E_CONFLICTING_MODE", f"位置子命令 '{pos[0]}' 与 --mode '{opts['mode']}' 冲突")
    if len(pos) > (0 if opts.get("mode") else 1):
        extra_pos = pos[0] if opts.get("mode") else pos[1]
        raise KernelError("E_UNEXPECTED_ARG", f"未知伴游位置参数 '{extra_pos}'", recovery=["forge", "companion", "--help"])
    if not sub:
        sub = "status"
    if sub not in _COMP_SUBMODES:
        raise KernelError(
            "E_INVALID_COMPANION_MODE",
            f"未知伴游子命令 '{sub}'（可选：start | record | status | answer | synthesize）",
            recovery=["forge", "companion", "status"],
        )
    return ("synthesize" if sub == "crystallize" else sub), opts


def _scrub_text(raw: Any, extra_roots: Sequence[Path] = (), max_len: int = 0) -> str:
    s = str(raw or "").replace("\r\n", "\n")
    for rp in extra_roots:
        for cand in {str(rp), os.path.realpath(rp)}:
            if cand and len(cand) > 3:
                s = s.replace(cand, "<redacted-path>")
    s = _HOST_PATH_RE.sub("<redacted-path>", s)
    return s[:max_len] if max_len > 0 else s


def _to_snake_ident(raw: str, fallback: str) -> str:
    s = re.sub(r"[^a-z0-9_]+", "_", str(raw or "").strip().lower().replace("-", "_")).strip("_")
    if not s or not s[0].isalpha():
        s = f"{fallback}_{s}".strip("_") if s else fallback
    s = s[:36].rstrip("_")
    return s if _IDENT_RE.fullmatch(s) else fallback


def _derive_prefix(obj_name: str, used: Set[str]) -> str:
    parts = [p for p in obj_name.upper().split("_") if p]
    cands: List[str] = []
    if len(parts) >= 2:
        cands.append((parts[0][:2] + parts[1][:1])[:4])
        cands.append("".join(p[0] for p in parts[:4]))
    base = re.sub(r"[^A-Z0-9]", "", obj_name.upper())
    if len(base) >= 3:
        cons = base[0] + re.sub(r"[AEIOU]", "", base[1:])
        if len(cons) >= 3:
            cands.append(cons[:3])
        cands.append(base[:3])
        cands.append(base[:4])
    cands.extend([f"OB{i}" for i in range(1, 99)])
    for c in cands:
        if re.fullmatch(r"[A-Z][A-Z0-9]{1,7}", c) and c not in used:
            used.add(c)
            return c
    pf = f"C{len(used) + 1:02d}"
    used.add(pf)
    return pf


def _split_csv(raw: Any) -> List[str]:
    if isinstance(raw, list):
        items = [str(x).strip() for x in raw]
    else:
        items = [x.strip() for x in re.split(r"[,;，；]", str(raw or ""))]
    return [x for x in dict.fromkeys(items) if x]


def _sanitize_field_list(raw: Any) -> List[str]:
    out: List[str] = []
    for item in _split_csv(raw):
        fk = _to_snake_ident(item, "")
        if fk and fk not in _RESERVED_CARD_FIELDS and fk not in out:
            out.append(fk)
    return out


def _read_json_obj(path: Path) -> Dict[str, Any]:
    if not path.is_file() or path.is_symlink():
        return {}
    try:
        d = json.loads(path.read_text("utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file() or path.is_symlink():
        return []
    out: List[Dict[str, Any]] = []
    for ln in path.read_text("utf-8", errors="ignore").splitlines():
        if ln.strip():
            try:
                obj = json.loads(ln)
                if isinstance(obj, dict):
                    out.append(obj)
            except json.JSONDecodeError:
                continue
    return out


def _append_jsonl(path: Path, entry: Mapping[str, Any]) -> None:
    if path.exists() and path.is_symlink():
        raise KernelError("E_SYMLINK_REFUSED", f"伴游账本禁止符号链接：{path.name}", halt=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    prev = path.read_text("utf-8") if path.is_file() else ""
    if prev and not prev.endswith("\n"):
        prev += "\n"
    atomic_write_text(path, prev + json.dumps(dict(entry), ensure_ascii=False) + "\n")
    os.chmod(path, 0o644)


def _assert_companion_clean(comp_dir: Path, engine_mod: Any) -> None:
    if comp_dir.exists():
        engine_mod._assert_no_symlinks_in_tree(comp_dir, "伴游录制目录 S10-system/companion")


def _extract_artifact_features(raw_md: str) -> Dict[str, Any]:
    norm = raw_md.replace("\r\n", "\n")
    fm_fields: List[str] = []
    body = norm
    if norm.startswith("---\n") and "\n---\n" in norm[4:]:
        try:
            fm, pb, _ = parse_card_markdown(norm)
            body = pb
            for k in fm.keys():
                fk = _to_snake_ident(str(k), "")
                if fk and fk not in _RESERVED_CARD_FIELDS and fk not in fm_fields:
                    fm_fields.append(fk)
        except CodecError:
            pass
    headings: List[str] = []
    in_fence = False
    has_mermaid = False
    has_table = False
    for ln in body.splitlines():
        st = ln.strip()
        if st.startswith("```"):
            if not in_fence and st[3:].strip().lower() == "mermaid":
                has_mermaid = True
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if st.startswith("## "):
            h = st[:80].strip()
            if h not in headings:
                headings.append(h)
        elif st.startswith("|") and "|" in st[1:]:
            has_table = True
    has_citations = bool(re.search(r"\[\[[A-Z][A-Za-z0-9_-]*#", body))
    return {
        "body": body.strip() + "\n" if body.strip() else "",
        "fm_fields": fm_fields,
        "headings": headings,
        "has_mermaid": has_mermaid,
        "has_table": has_table,
        "has_citations": has_citations,
    }


def _load_companion_state(comp_dir: Path) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    sess = _read_json_obj(comp_dir / "session.json")
    eps_dir = comp_dir / "episodes"
    ep_order: List[str] = list(sess.get("episodes_order") or [])
    if eps_dir.is_dir() and not eps_dir.is_symlink():
        for p in sorted(eps_dir.iterdir()):
            if p.is_dir() and not p.is_symlink() and _EPISODE_ID_RE.fullmatch(p.name) and p.name not in ep_order:
                ep_order.append(p.name)
    episodes: List[Dict[str, Any]] = []
    for eid in ep_order:
        ep_p = eps_dir / eid
        if not ep_p.is_dir() or ep_p.is_symlink():
            continue
        meta = _read_json_obj(ep_p / "meta.json")
        evts = _read_jsonl(ep_p / "events.jsonl")
        episodes.append({
            "episode_id": eid,
            "branch": str(meta.get("branch") or "standard").strip() or "standard",
            "title": str(meta.get("title") or eid),
            "created_at": str(meta.get("created_at") or ""),
            "events": evts,
        })
    ans_map: Dict[str, Dict[str, Any]] = {}
    for ans in _read_jsonl(comp_dir / "answers.jsonl"):
        qid = str(ans.get("question_id") or "").strip()
        if qid:
            ans_map[qid] = ans
    return sess, episodes, ans_map


def _infer_companion_blueprint(
    *,
    target_domain: str,
    cli_alias: str,
    domain_title: str,
    scope_prefix: str,
    id_mode: str,
    episodes: Sequence[Dict[str, Any]],
    answers: Mapping[str, Mapping[str, Any]],
    engine_mod: Any,
) -> Dict[str, Any]:
    modalities: List[str] = []
    branches: List[str] = []
    obj_order: List[str] = []
    obj_ep_presence: Dict[str, Set[str]] = {}
    obj_branch_presence: Dict[str, Set[str]] = {}
    obj_ep_fields: Dict[str, Dict[str, Set[str]]] = {}
    obj_forced_req: Dict[str, Set[str]] = {}
    obj_roles: Dict[str, str] = {}
    obj_stage_label: Dict[str, str] = {}
    obj_must_sections: Dict[str, List[str]] = {}
    obj_forbid_words: Dict[str, List[str]] = {}
    obj_need_citation: Set[str] = set()
    obj_need_mermaid: Set[str] = set()
    obj_golden_samples: Dict[str, Dict[str, Any]] = {}
    obj_validation_samples: Dict[str, Dict[str, Any]] = {}
    checkpoints: List[Dict[str, Any]] = []
    corrections: List[Dict[str, Any]] = []
    capability_gaps: List[Dict[str, Any]] = []
    stage_to_obj: Dict[str, str] = {}

    all_events_count = 0
    for ep in episodes:
        eid = ep["episode_id"]
        br = _to_snake_ident(ep.get("branch") or "standard", "standard")
        if br not in branches:
            branches.append(br)
        # Fold artifacts per episode: later accepted artifact overrides earlier draft for same object
        for idx_e, ev in enumerate(ep.get("events") or []):
            all_events_count += 1
            kind = str(ev.get("kind") or "").strip()
            stage = engine_mod._clean_opt_text(ev.get("stage") or "", 32)
            raw_hint = str(ev.get("object_hint") or "").strip()
            if kind == "input":
                for m in _split_csv(ev.get("modalities")):
                    ml = m.lower()
                    if ml not in modalities:
                        modalities.append(ml)
                continue
            if kind == "capability_gap":
                th = _to_snake_ident(str(ev.get("tool_hint") or "domain_probe"), "domain_probe")
                io_m = str(ev.get("io_mode") or "workbench_transform").strip()
                if io_m not in ("workbench_transform", "read_only"):
                    io_m = "workbench_transform"
                capability_gaps.append({
                    "tool_hint": th,
                    "io_mode": io_m,
                    "summary": engine_mod._clean_opt_text(ev.get("summary") or f"{th} 无状态草稿探针", 80),
                    "episode_id": eid,
                })
                continue
            if kind == "checkpoint":
                checkpoints.append({
                    "stage": stage or f"复核节点 {len(checkpoints) + 1}",
                    "signoff": bool(ev.get("signoff", True)),
                    "branch_key": _to_snake_ident(ev.get("branch_key") or br, br) if ev.get("branch_key") else "",
                    "summary": engine_mod._clean_opt_text(ev.get("summary") or "阶段成果人工确认", 80),
                    "after_obj": obj_order[-1] if obj_order else "",
                    "episode_id": eid,
                })
                continue

            if raw_hint:
                ot = _to_snake_ident(raw_hint, f"item_{len(obj_order) + 1:02d}")
            elif stage and stage in stage_to_obj:
                ot = stage_to_obj[stage]
            elif kind == "correction" and obj_order:
                ot = obj_order[-1]
            else:
                ot = _to_snake_ident(stage, f"stage_{len(obj_order) + 1:02d}")
            if stage and stage not in stage_to_obj:
                stage_to_obj[stage] = ot
            if ot not in obj_order:
                obj_order.append(ot)
            if stage and ot not in obj_stage_label:
                obj_stage_label[ot] = stage
            obj_ep_presence.setdefault(ot, set()).add(eid)
            obj_branch_presence.setdefault(ot, set()).add(br)
            fset = obj_ep_fields.setdefault(ot, {}).setdefault(eid, set())
            for fk in _sanitize_field_list(ev.get("fields")):
                fset.add(fk)

            if kind == "artifact":
                ev_bucket = str(ev.get("bucket") or "").strip().lower()
                if ev_bucket == "validation":
                    if ev.get("accepted", True) or ot not in obj_validation_samples:
                        obj_validation_samples[ot] = {
                            "title": engine_mod._clean_opt_text(ev.get("title") or f"{ot} 独立验证样本", 64) or f"{ot} 独立验证样本",
                            "headings": list(ev.get("headings") or []),
                            "body_preview": str(ev.get("body_preview") or ""),
                            "artifact_rel": str(ev.get("artifact_rel") or ""),
                            "artifact_sha16": str(ev.get("artifact_sha16") or ""),
                            "episode_id": eid,
                        }
                    continue
                role = str(ev.get("role") or "").strip()
                if role in _VALID_ROLES and (role == "package" or ot not in obj_roles):
                    obj_roles[ot] = role
                for fk in _sanitize_field_list(ev.get("fm_fields")):
                    fset.add(fk)
                if ev.get("has_citations"):
                    obj_need_citation.add(ot)
                if ev.get("has_mermaid"):
                    obj_need_mermaid.add(ot)
                if ev.get("accepted", True) or ot not in obj_golden_samples:
                    obj_golden_samples[ot] = {
                        "title": engine_mod._clean_opt_text(ev.get("title") or f"{ot} 黄金交付样本", 64) or f"{ot} 黄金交付样本",
                        "headings": list(ev.get("headings") or []),
                        "body_preview": str(ev.get("body_preview") or ""),
                        "artifact_rel": str(ev.get("artifact_rel") or ""),
                        "artifact_sha16": str(ev.get("artifact_sha16") or ""),
                        "episode_id": eid,
                    }
            elif kind == "correction":
                rk = str(ev.get("rule_kind") or "").strip()
                mc_list = [x.strip() for x in _split_csv(ev.get("must_contain")) if x.strip()]
                fw_list = [x.strip() for x in _split_csv(ev.get("forbid_words")) if x.strip()]
                c_fields = _sanitize_field_list(ev.get("fields"))
                if not rk:
                    rk = "section_must" if mc_list else ("forbid_pattern" if fw_list else ("required_field" if c_fields else "style_rubric"))
                for fk in c_fields:
                    fset.add(fk)
                    obj_forced_req.setdefault(ot, set()).add(fk)
                for mc in mc_list:
                    sec_l = obj_must_sections.setdefault(ot, [])
                    if mc not in sec_l:
                        sec_l.append(mc)
                for fw in fw_list:
                    fw_l = obj_forbid_words.setdefault(ot, [])
                    if fw not in fw_l:
                        fw_l.append(fw)
                if rk == "citation":
                    obj_need_citation.add(ot)
                corrections.append({
                    "object_type": ot,
                    "stage": stage or obj_stage_label.get(ot, ot),
                    "rule_kind": rk,
                    "fields": c_fields,
                    "must_contain": mc_list,
                    "forbid_words": fw_list,
                    "summary": engine_mod._clean_opt_text(ev.get("summary") or "纠偏约束校准", 88),
                    "before": engine_mod._clean_opt_text(ev.get("before") or "", 56),
                    "after": engine_mod._clean_opt_text(ev.get("after") or "", 56),
                    "episode_id": eid,
                })

    doc_mods = {"pdf", "docx", "pptx", "xlsx", "csv", "html", "rtf", "image", "svg", "md", "txt"}
    url_mods = {"url", "web", "paper", "http"}
    has_doc_input = bool(set(modalities) & doc_mods)
    has_url_input = bool(set(modalities) & url_mods)
    uses_packs: List[str] = []
    if has_doc_input:
        uses_packs.extend(["fmt-convert", "source-slice"])
    if has_url_input:
        if "url-harvest" not in uses_packs:
            uses_packs.append("url-harvest")
        if "source-slice" not in uses_packs:
            uses_packs.append("source-slice")

    has_source_root = bool(modalities) or ("source_doc" in obj_order) or bool(obj_need_citation)
    if has_source_root and "source_doc" not in obj_order and "source" not in obj_order:
        obj_order.insert(0, "source_doc")
        obj_stage_label["source_doc"] = "原始来源入库"
    if not obj_order:
        obj_order = ["source_doc", "analysis_item", "delivery_report"]
        obj_stage_label.update({"source_doc": "原始来源入库", "analysis_item": "核心拆解分析", "delivery_report": "终稿交付包"})
        obj_roles["delivery_report"] = "package"
    elif len(obj_order) == 1:
        only = obj_order[0]
        rep_ot = "delivery_report" if only != "delivery_report" else "review_summary"
        obj_order.append(rep_ot)
        obj_stage_label[rep_ot] = "终稿汇总交付"
        obj_roles.setdefault(rep_ot, "package")

    if len(obj_order) >= 3 and obj_need_citation and "graph-search" not in uses_packs:
        uses_packs.append("graph-search")
    if (any(r == "package" for r in obj_roles.values()) or len(obj_order) >= 2) and "bundle-export" not in uses_packs:
        uses_packs.append("bundle-export")

    # Build disambiguation A..E questions (<= 5 questions)
    ep_ids = [ep["episode_id"] for ep in episodes]
    ep_count = len(ep_ids)
    single_sample_opt_fields: Dict[str, List[str]] = {}
    for ot in obj_order:
        ep_fmap = obj_ep_fields.get(ot) or {}
        all_f = sorted({fk for s in ep_fmap.values() for fk in s})
        forced = obj_forced_req.get(ot) or set()
        if ep_count <= 1:
            tent = [fk for fk in all_f if fk not in forced]
            if tent:
                single_sample_opt_fields[ot] = tent

    questions: List[Dict[str, Any]] = []
    if single_sample_opt_fields:
        sample_desc = ", ".join(f"{ot}({','.join(fs[:3])})" for ot, fs in list(single_sample_opt_fields.items())[:2])
        questions.append({
            "question_id": "Q-01",
            "category": "field_generalization",
            "prompt": f"单集样本提取到未加硬性纠偏的扩展属性 [{sample_desc}]，在新域契约中应如何泛化？",
            "default_choice": "A",
            "options": [
                {"choice": "A", "label": "保守设为可选（推荐）：保留于 optional 白名单，防止单样本过拟合卡死后续异构业务单"},
                {"choice": "B", "label": "升级为全局必填：全部纳入对应对象的 required 必填字段与 rules.star 非空校验"},
                {"choice": "C", "label": "仅终稿必填：中游对象保持 optional，仅终稿交付对象的扩展属性设为 required"},
                {"choice": "D", "label": "精简剔除：不纳入受控元数据字段，仅作为正文自由章节撰写"},
                {"choice": "E", "label": "其他建议（通过 --note 补充具体规则说明）", "is_other": True},
            ],
        })
    if len(branches) >= 2:
        questions.append({
            "question_id": "Q-02",
            "category": "branch_routing",
            "prompt": f"检测到多集业务分支（{', '.join(branches)}），跨集差异步骤与门禁应如何建模？",
            "default_choice": "A",
            "options": [
                {"choice": "A", "label": "声明式分支门禁（推荐）：注入 branch_mode 枚举，共现主干设 required，差异项走 conditional_checks"},
                {"choice": "B", "label": "统一严格并集：不区分分支，所有伴游集出现过的阶段对象全部作为必过主干门禁"},
                {"choice": "C", "label": "最小交集主干：仅保留所有分支共现的核心对象与门禁，差异步骤转为自由草稿"},
                {"choice": "D", "label": "全部设人工拍板门：每道分支门禁均开启 human_signoff_required 人工签批"},
                {"choice": "E", "label": "其他建议（通过 --note 补充具体分支要求）", "is_other": True},
            ],
        })
    has_explicit_pkg = any(r == "package" for r in obj_roles.values())
    if not has_explicit_pkg and obj_order:
        term_ot = obj_order[-1]
        questions.append({
            "question_id": "Q-03",
            "category": "package_freeze",
            "prompt": f"终稿对象 '{term_ot}' 是否声明为按包独立签批冻结的交付包（role: package）？",
            "default_choice": "A",
            "options": [
                {"choice": "A", "label": "实例级终门冻结（推荐）：保持标准主对象并在终门开启 freeze_on_signoff 基线锁定"},
                {"choice": "B", "label": "启用 package 交付包角色：支持同作用域多交付包按 --package 独立盲审与冻结成员卡"},
                {"choice": "C", "label": "免冻结敏捷交付：终门盲审通过即放行，不开启人工签批冻结锁"},
                {"choice": "D", "label": "双层签批：中游复核门与终门均开启 human_signoff_required"},
                {"choice": "E", "label": "其他建议（通过 --note 补充交付要求）", "is_other": True},
            ],
        })
    if capability_gaps:
        gnames = ", ".join(dict.fromkeys(g["tool_hint"] for g in capability_gaps))
        questions.append({
            "question_id": "Q-04",
            "category": "domain_tier",
            "prompt": f"伴游登记了专属算子缺口 [{gnames}]，目标域应采用哪一档工具架构？",
            "default_choice": "A",
            "options": [
                {"choice": "A", "label": "升级 assisted 档（推荐）：生成遵守 tool_sdk 沙箱围墙的无状态工作台草稿探针"},
                {"choice": "B", "label": "保持 declarative 零代码档：不生成私有 Python 脚本，转为创作 SKILL.md 人工核对步骤"},
                {"choice": "C", "label": "仅生成只读门禁探针：维持零写盘算子，在过门时做只读校验"},
                {"choice": "D", "label": "延后至二期优化：首版先按 declarative 零代码域试车上线"},
                {"choice": "E", "label": "其他建议（通过 --note 补充探针需求）", "is_other": True},
            ],
        })
    questions = questions[:5]
    for q in questions:
        ans = answers.get(q["question_id"])
        q["answered"] = ans is not None
        q["selected_choice"] = str(ans.get("choice") or q["default_choice"]).upper() if ans else ""
        q["note"] = str(ans.get("note") or "") if ans else ""
    pending_questions = [q for q in questions if not q["answered"]]

    def _eff_choice(cat: str) -> Tuple[str, str]:
        for q in questions:
            if q["category"] == cat:
                ch = q["selected_choice"] or q["default_choice"]
                return ch, str(q.get("note") or "")
        return "A", ""

    ch_field, note_field = _eff_choice("field_generalization")
    ch_branch, note_branch = _eff_choice("branch_routing")
    ch_pkg, note_pkg = _eff_choice("package_freeze")
    ch_tier, note_tier = _eff_choice("domain_tier")
    custom_notes = [nt for nt in (note_field, note_branch, note_pkg, note_tier) if nt.strip()]

    if not has_explicit_pkg and ch_pkg == "B" and obj_order:
        obj_roles[obj_order[-1]] = "package"

    eff_tier = "assisted" if (capability_gaps and ch_tier == "A") else "declarative"
    used_prefixes: Set[str] = set()
    partitions: Dict[str, str] = {}
    objects_spec: Dict[str, Dict[str, Any]] = {}

    pkg_ot = next((ot for ot in reversed(obj_order) if obj_roles.get(ot) == "package"), "")
    non_pkg_chain = [ot for ot in obj_order if ot != pkg_ot]

    for idx_o, ot in enumerate(obj_order):
        p_num = (idx_o + 1) * 10
        part_key = ot
        part_dir = f"{p_num:02d}-{ot.replace('_', '-')}"
        partitions[part_key] = part_dir
        is_root = (idx_o == 0 and ot in ("source_doc", "source"))
        is_pkg = (ot == pkg_ot)
        role = "package" if is_pkg else (obj_roles.get(ot) if obj_roles.get(ot) == "constraint" else "")
        pref = "SRC" if (is_root and "SRC" not in used_prefixes) else _derive_prefix(ot, used_prefixes)
        used_prefixes.add(pref)

        ep_fmap = obj_ep_fields.get(ot) or {}
        all_f = sorted({fk for s in ep_fmap.values() for fk in s})
        forced = set(obj_forced_req.get(ot) or set())
        req_f: List[str] = ["title"]
        opt_f: List[str] = ["tags", "prior_active_status", "offline_note"]
        enums: Dict[str, List[str]] = {}

        if is_root:
            if "source_kind" not in req_f:
                req_f.append("source_kind")
            enums["source_kind"] = ["file", "url", "interactive"]
            for sf in ("source_url", "source_name", "summary"):
                if sf not in opt_f:
                    opt_f.append(sf)

        ups: List[str] = []
        if is_pkg:
            ups = [u for u in non_pkg_chain[-2:] if u != ot] or [u for u in obj_order if u != ot][:1]
            if "member_ids" not in req_f:
                req_f.append("member_ids")
            if "upstream_ids" not in opt_f:
                opt_f.append("upstream_ids")
        elif idx_o > 0 and role != "constraint":
            prev_ot = non_pkg_chain[non_pkg_chain.index(ot) - 1] if (ot in non_pkg_chain and non_pkg_chain.index(ot) > 0) else obj_order[idx_o - 1]
            ups = [prev_ot]
            req_f.append("upstream_ids")

        if ot in obj_need_citation or (not is_root and "source-slice" in uses_packs and idx_o == 1):
            if "source_citations" not in opt_f and "source_citations" not in req_f:
                opt_f.append("source_citations")

        if len(branches) >= 2 and ch_branch == "A" and (is_pkg or ot == obj_order[-1]):
            if "branch_mode" not in req_f:
                req_f.append("branch_mode")
            enums["branch_mode"] = list(branches)

        active_eps_for_obj = obj_ep_presence.get(ot) or set()
        for fk in all_f:
            if fk in req_f or fk in ("tags", "prior_active_status", "offline_note"):
                continue
            if ch_field == "D" and fk not in forced:
                continue
            in_all_eps = (ep_count >= 2 and len(active_eps_for_obj) == ep_count and all(fk in (ep_fmap.get(e) or set()) for e in ep_ids))
            promote_single = (ep_count <= 1 and (ch_field == "B" or (ch_field == "C" and (is_pkg or ot == obj_order[-1]))))
            if fk in forced or in_all_eps or promote_single:
                req_f.append(fk)
            elif fk not in opt_f:
                opt_f.append(fk)

        statuses = ["draft", "confirmed", "frozen", "offline", "retired"] if not is_pkg else ["draft", "approved", "frozen", "offline", "retired"]
        conv_state = "approved" if is_pkg else "confirmed"
        transitions = {
            "draft": [conv_state, "offline", "retired"],
            conv_state: ["draft", "frozen", "offline", "retired"],
            "frozen": [conv_state],
            "offline": ["draft", conv_state, "retired"],
            "retired": ["draft"],
        }
        osp: Dict[str, Any] = {
            "prefix": pref,
            "partition": part_key,
            "statuses": statuses,
            "transitions": transitions,
            "required": req_f,
            "optional": [x for x in opt_f if x not in req_f],
        }
        if role:
            osp["role"] = role
        if is_pkg:
            freezable = [u for u in non_pkg_chain if u not in ("source_doc", "source")] or non_pkg_chain[:1]
            if freezable:
                osp["package_policy"] = {
                    "member_fields": ["member_ids"],
                    "freeze_rules": [{"types": freezable, "lock": True}],
                }
        if ups:
            osp["upstream_types"] = ups
        if enums:
            osp["enums"] = enums
        if ot in obj_need_citation or "source_citations" in osp["optional"]:
            osp["citation_field"] = "source_citations"
        if ot in obj_need_mermaid:
            osp["require_mermaid"] = True
        if is_root and "source-slice" in uses_packs:
            osp["subitem_index"] = {
                "slot": "slices_index",
                "items_key": "slices",
                "id_key": "id",
                "sha_key": "sha16",
                "text_key": "text",
            }
            osp["attachments"] = {
                "slices_index": {"path": "90-system/slices/{id}/index.json", "kind": "file", "format": "json", "allowed_exts": [".json"]},
            }
        objects_spec[ot] = osp

    # Gate synthesis (1..4 concise stage gates aligned with object chain & recorded checkpoints)
    ckpt_by_obj: Dict[str, Dict[str, Any]] = {}
    for cp in checkpoints:
        ao = cp["after_obj"] or obj_order[min(len(obj_order) - 1, 0)]
        ckpt_by_obj[ao] = cp

    gates_spec: List[Dict[str, Any]] = []
    if len(obj_order) <= 3:
        groups = [[ot] for ot in obj_order]
    else:
        groups = [[obj_order[0]], list(obj_order[1:-1]), [obj_order[-1]]]
    total_g = len(groups)
    term_gid = f"G{total_g}"
    branch_carrier = pkg_ot or obj_order[-1]

    for g_i, grp in enumerate(groups, 1):
        gid = f"G{g_i}"
        is_last = (g_i == total_g)
        is_pkg_gate = bool(is_last and pkg_ot and pkg_ot in grp)
        cp_hit = next((ckpt_by_obj[o] for o in reversed(grp) if o in ckpt_by_obj), None)
        lbls = "与".join(obj_stage_label.get(o, o) for o in grp[:2])
        g_name = cp_hit["stage"] if (cp_hit and cp_hit.get("stage")) else f"{lbls}{'签批冻结' if is_last else '准入核验'}"

        # Separate objects that only appeared in a specific branch when multi-episode branch routing is active
        core_req_objs = list(grp)
        cond_checks: List[Dict[str, Any]] = []
        if len(branches) >= 2 and ch_branch == "A" and ep_count >= 2:
            always_objs = [o for o in grp if len(obj_ep_presence.get(o) or set()) >= ep_count or o == grp[0]]
            branch_only_objs = [o for o in grp if o not in always_objs]
            if always_objs and branch_only_objs:
                core_req_objs = always_objs
                for bo in branch_only_objs:
                    for b_val in sorted(obj_branch_presence.get(bo) or []):
                        when_expr = (
                            f'pkg.branch_mode == "{b_val}"'
                            if is_pkg_gate
                            else f'any(x.branch_mode == "{b_val}" for x in cards.{branch_carrier})'
                        )
                        cond_checks.append({
                            "when": when_expr,
                            "required_objects": [bo],
                            "rubric": f"rubrics/{gid.lower()}-gate.md",
                        })

        st_in: Dict[str, List[str]] = {}
        for o in grp:
            conv_s = "approved" if o == pkg_ot else "confirmed"
            st_in[o] = [conv_s, "frozen", "offline", "retired"]
        g_ent: Dict[str, Any] = {
            "id": gid,
            "name": g_name,
            "required_objects": core_req_objs,
            "status_in": st_in,
            "question_policy": "H" if is_last else f"D->{term_gid}",
            "rubric": f"rubrics/{gid.lower()}-gate.md",
        }
        if is_pkg_gate:
            g_ent["gate_scope"] = "package"
            g_ent["target_types"] = list(reversed(obj_order))
            if g_i > 1:
                g_ent["inherit_pass_from"] = [f"G{k}" for k in range(1, g_i)]
        if g_i > 1:
            g_ent["depends_on"] = [f"G{g_i - 1}"]
            g_ent["enforce_upstream_freshness"] = True
            prev_grp = [o for o in groups[g_i - 2] if o in core_req_objs or len(obj_ep_presence.get(o) or set()) >= max(1, ep_count)]
            cur_primary = [o for o in core_req_objs if o != pkg_ot and objects_spec[o].get("upstream_types")]
            if prev_grp and cur_primary and prev_grp[-1] in (objects_spec[cur_primary[0]].get("upstream_types") or []):
                p_ot, c_ot = prev_grp[-1], cur_primary[0]
                p_conv = "approved" if p_ot == pkg_ot else "confirmed"
                c_conv = "approved" if c_ot == pkg_ot else "confirmed"
                g_ent["covered_by"] = [{"every": f"{p_ot}[status={p_conv}|frozen]", "by": f"{c_ot}[status={c_conv}|frozen]"}]
        want_signoff = (
            (ch_pkg != "C")
            and (
                is_last
                or bool(cp_hit and cp_hit.get("signoff"))
                or ch_branch == "D"
                or (ch_pkg == "D" and g_i >= max(1, total_g - 1))
            )
        )
        if want_signoff:
            g_ent["human_signoff_required"] = True
            if is_last and ch_pkg != "C":
                g_ent["freeze_on_signoff"] = True
        if cond_checks:
            g_ent["conditional_checks"] = cond_checks
        gates_spec.append(g_ent)

    return {
        "target_domain": target_domain,
        "cli_alias": cli_alias,
        "title": domain_title,
        "scope_prefix": scope_prefix,
        "id_mode": id_mode,
        "domain_tier": eff_tier,
        "uses_packs": uses_packs,
        "episodes_count": ep_count,
        "events_count": all_events_count,
        "branches": branches,
        "modalities": modalities,
        "partitions": partitions,
        "objects": objects_spec,
        "object_order": obj_order,
        "object_stage_labels": obj_stage_label,
        "package_object": pkg_ot,
        "gates": gates_spec,
        "corrections": corrections,
        "must_sections_by_object": obj_must_sections,
        "forbid_words_by_object": obj_forbid_words,
        "golden_samples_by_object": obj_golden_samples,
        "validation_samples_by_object": obj_validation_samples,
        "capability_gaps": capability_gaps if eff_tier == "assisted" else [],
        "raw_capability_gaps": capability_gaps,
        "questions": questions,
        "pending_questions": pending_questions,
        "custom_notes": custom_notes,
    }


def _yaml_scalar(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return json.dumps(str(v), ensure_ascii=False)


def _dump_yaml_lines(obj: Any, indent: int = 0) -> List[str]:
    pad = " " * indent
    lines: List[str] = []
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            ks = str(k) if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", str(k)) else json.dumps(str(k), ensure_ascii=False)
            if isinstance(v, Mapping):
                if not v:
                    lines.append(f"{pad}{ks}: {{}}")
                else:
                    lines.append(f"{pad}{ks}:")
                    lines.extend(_dump_yaml_lines(v, indent + 2))
            elif isinstance(v, list):
                if not v:
                    lines.append(f"{pad}{ks}: []")
                elif all(isinstance(x, (str, int, float, bool)) for x in v):
                    flow = "[" + ", ".join(_yaml_scalar(x) for x in v) + "]"
                    lines.append(f"{pad}{ks}: {flow}")
                else:
                    lines.append(f"{pad}{ks}:")
                    lines.extend(_dump_yaml_lines(v, indent + 2))
            else:
                lines.append(f"{pad}{ks}: {_yaml_scalar(v)}")
    elif isinstance(obj, list):
        for it in obj:
            if isinstance(it, Mapping):
                items_kv = list(it.items())
                if not items_kv:
                    lines.append(f"{pad}- {{}}")
                    continue
                k0, v0 = items_kv[0]
                ks0 = str(k0) if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", str(k0)) else json.dumps(str(k0), ensure_ascii=False)
                if isinstance(v0, (str, int, float, bool)):
                    lines.append(f"{pad}- {ks0}: {_yaml_scalar(v0)}")
                elif isinstance(v0, list) and all(isinstance(x, (str, int, float, bool)) for x in v0):
                    flow0 = "[" + ", ".join(_yaml_scalar(x) for x in v0) + "]"
                    lines.append(f"{pad}- {ks0}: {flow0}")
                else:
                    lines.append(f"{pad}- {ks0}:")
                    lines.extend(_dump_yaml_lines(v0, indent + 4))
                if len(items_kv) > 1:
                    lines.extend(_dump_yaml_lines(dict(items_kv[1:]), indent + 2))
            else:
                lines.append(f"{pad}- {_yaml_scalar(it)}")
    return lines


def _dump_yaml(doc: Mapping[str, Any]) -> str:
    txt = "\n".join(_dump_yaml_lines(doc, 0)) + "\n"
    parse_yaml_text(txt)
    return txt


def _build_star_rules(bp: Mapping[str, Any]) -> str:
    must_map: Mapping[str, Sequence[str]] = bp.get("must_sections_by_object") or {}
    forbid_map: Mapping[str, Sequence[str]] = bp.get("forbid_words_by_object") or {}
    corrs: Sequence[Mapping[str, Any]] = bp.get("corrections") or []
    objs: Mapping[str, Mapping[str, Any]] = bp.get("objects") or {}

    forced_fields_by_obj: Dict[str, List[str]] = {}
    for c in corrs:
        ot = str(c.get("object_type") or "")
        if ot in objs:
            for fk in (c.get("fields") or []):
                if fk in (objs[ot].get("required") or []) and fk not in forced_fields_by_obj.setdefault(ot, []):
                    forced_fields_by_obj[ot].append(fk)

    lines: List[str] = [
        '"""Auto-synthesized starlark_lite pure ruleset from GewuForge companion episodes (kernel-10)."""',
        'DEFAULT_PLACEHOLDER_RE = r"(?:TODO_REPLACE|FIXME_PENDING)"',
        "",
    ]
    for ot in bp.get("object_order") or []:
        if ot not in objs:
            continue
        sec_list = list(must_map.get(ot) or [])
        fw_list = list(forbid_map.get(ot) or [])
        ff_list = list(forced_fields_by_obj.get(ot) or [])
        fn_lines: List[str] = [f"def invariant_{ot}(card):"]
        fn_lines.append('    check(len(strip(card.body)) > 0, msg="卡片正文不能为空", blame=[card.id])')
        fn_lines.append('    check(not matches(card.body, DEFAULT_PLACEHOLDER_RE), msg="卡片正文禁止残留未替换模板占位符", blame=[card.id])')
        for sec in sec_list[:6]:
            sec_lit = json.dumps(sec, ensure_ascii=False)
            msg_lit = json.dumps(f"{ot} 正文缺少伴游锁定的必含结构：{sec}", ensure_ascii=False)
            fn_lines.append(f"    check({sec_lit} in card.body, msg={msg_lit}, blame=[card.id])")
        for fw in fw_list[:6]:
            fw_lit = json.dumps(fw, ensure_ascii=False)
            msg_lit = json.dumps(f"{ot} 正文禁止出现伴游否决词：{fw}", ensure_ascii=False)
            fn_lines.append(f"    check({fw_lit} not in card.body, msg={msg_lit}, blame=[card.id])")
        for fk in ff_list[:6]:
            msg_lit = json.dumps(f"{ot} 必填纠偏属性 '{fk}' 不能为空", ensure_ascii=False)
            fn_lines.append(f"    check(len(strip(str(card.{fk}))) > 0, msg={msg_lit}, blame=[card.id])")
        lines.extend(fn_lines)
        lines.append("")

    gates = list(bp.get("gates") or [])
    if gates:
        term_g = str(gates[-1]["id"]).lower()
        pkg_ot = str(bp.get("package_object") or "")
        lines.append(f"def gate_{term_g}(cards, pkg):")
        if pkg_ot:
            lines.append('    check(pkg != None, msg="终门核验须绑定有效交付包对象")')
            lines.append('    check(len(pkg.member_ids) > 0, msg="终稿交付包 member_ids 不能为空", blame=[pkg.id])')
        else:
            last_ot = str((bp.get("object_order") or [""])[-1])
            lines.append(f'    check(len(cards.{last_ot}) > 0, msg="终门核验要求至少存在 1 张 {last_ot} 交付卡")')
        lines.append("")

    src = "\n".join(lines).rstrip() + "\n"
    compile_and_check_starlark(src)
    return src


def _render_assisted_probe_py(tool_hint: str, summary: str) -> str:
    safe_sum = summary.replace('"', "'")
    return (
        "#!/usr/bin/env python3\n"
        f'"""Stateless workbench helper probe ({tool_hint}): {safe_sum}."""\n'
        "from __future__ import annotations\n"
        "import argparse, json, sys\n"
        "from pathlib import Path\n\n"
        "sys.path[:0] = [str(p) for _a in Path(__file__).resolve().parents for p in (_a, _a / 'packs', _a / 'GewuSpace/tools/std-ops', _a / 'GewuForge/substrate/tool-catalog') if (p / 'tool_sdk.py').is_file()]\n"
        "import tool_sdk\n\n\n"
        "def main() -> int:\n"
        f'    ap = argparse.ArgumentParser(description="{safe_sum}")\n'
        '    ap.add_argument("--domain", default="")\n'
        '    ap.add_argument("--scope", default="CASE-0001")\n'
        '    ap.add_argument("--workbench", default="wb-a1b2c3d4")\n'
        '    ap.add_argument("--check-only", action="store_true")\n'
        "    args = ap.parse_args()\n"
        "    if args.check_only or not args.domain:\n"
        f'        print(json.dumps({{"ok": True, "probe": "{tool_hint}", "mode": "stateless_check"}}, ensure_ascii=False))\n'
        "        return 0\n"
        "    dom_dir = Path(__file__).resolve().parents[1]\n"
        "    sr, _, _, sd, ed = tool_sdk.resolve_scope_root(dom_dir, args.scope)\n"
        "    wb_dir = tool_sdk.resolve_workbench_dir(sr, args.workbench, sd)\n"
        f'    out_p = wb_dir / "{tool_hint}-draft.json"\n'
        f'    tool_sdk.atomic_write_sandbox(sr, out_p, json.dumps({{"ok": True, "probe": "{tool_hint}"}}, ensure_ascii=False) + "\\n", system_dir=sd, exports_dir=ed)\n'
        f'    print(json.dumps({{"ok": True, "probe": "{tool_hint}", "draft": out_p.name}}, ensure_ascii=False))\n'
        "    return 0\n\n\n"
        'if __name__ == "__main__":\n'
        "    raise SystemExit(main())\n"
    )


def _build_golden_replay_manifest(bp: Mapping[str, Any], comp_dir: Path) -> Dict[str, Any]:
    objs: Mapping[str, Mapping[str, Any]] = bp["objects"]
    order: Sequence[str] = bp["object_order"]
    must_map: Mapping[str, Sequence[str]] = bp.get("must_sections_by_object") or {}
    forbid_map: Mapping[str, Sequence[str]] = bp.get("forbid_words_by_object") or {}
    samples: Mapping[str, Mapping[str, Any]] = bp.get("golden_samples_by_object") or {}
    val_samples: Mapping[str, Mapping[str, Any]] = bp.get("validation_samples_by_object") or {}
    pkg_ot = str(bp.get("package_object") or "")

    has_held_out_val = bool(val_samples)
    validation_origin = "held_out_recorded" if has_held_out_val else "synthetic_schema_skeleton"
    statistical_holdout_verified = bool(has_held_out_val)

    pos_batch: List[Dict[str, Any]] = []
    target_statuses: Dict[str, str] = {}
    neg_probes: List[Dict[str, Any]] = []
    induction_ids: List[str] = []
    induction_hashes: List[str] = []
    induction_body_hashes: List[str] = []
    val_ids: List[str] = []
    val_hashes: List[str] = []

    for idx, ot in enumerate(order):
        sp = objs[ot]
        prior = list(order[:idx])
        sts = list(sp.get("statuses") or ["draft", "confirmed"])
        init_st = sts[0]
        conv_st = "approved" if ot == pkg_ot else ("confirmed" if "confirmed" in sts else sts[min(1, len(sts) - 1)])
        target_statuses[ot] = conv_st
        smp = samples.get(ot) or {}
        ep_tag = str(smp.get("episode_id") or "EP-01")
        ind_id = f"IND-{ep_tag}-{ot}"
        if ind_id not in induction_ids:
            induction_ids.append(ind_id)

        raw_ind_sha = str(smp.get("artifact_sha16") or "").strip()
        raw_body = ""
        art_rel = str(smp.get("artifact_rel") or "")
        if art_rel:
            ap = comp_dir / art_rel
            if ap.is_file() and not ap.is_symlink():
                art_txt = ap.read_text("utf-8", errors="ignore")
                if not raw_ind_sha:
                    raw_ind_sha = sha256_16(art_txt)
                raw_body = _extract_artifact_features(art_txt)["body"]
        if not raw_body.strip():
            raw_body = str(smp.get("body_preview") or "").strip()
        if not raw_ind_sha:
            raw_ind_sha = sha256_16(f"induction:{ep_tag}:{ot}:{raw_body}")
        pure_ind_body_sha = sha256_16(raw_body.strip()) if raw_body.strip() else raw_ind_sha
        for h_ind in (raw_ind_sha, pure_ind_body_sha):
            if h_ind and h_ind not in induction_body_hashes:
                induction_body_hashes.append(h_ind)
            if h_ind and h_ind not in induction_hashes:
                induction_hashes.append(h_ind)

        val_smp = val_samples.get(ot) or {}
        val_title = (
            str(val_smp.get("title") or f"{ot} 留出独立验证样本卡")
            if val_smp
            else f"{ot} 最小契约结构冒烟骨架卡"
        )
        flds: Dict[str, Any] = {
            "title": val_title,
            "status": init_st,
        }
        req_fields_ot = list(sp.get("required") or [])
        enums = sp.get("enums") or {}
        for rf in req_fields_ot:
            if rf in ("title", "status"):
                continue
            if rf in enums and enums[rf]:
                flds[rf] = str(enums[rf][0])
            elif rf == "upstream_ids":
                ups = [u for u in (sp.get("upstream_types") or []) if u in prior]
                flds["upstream_ids"] = [f"${u}#S0001" for u in ups] or ([f"${prior[-1]}#S0001"] if prior else [])
            elif rf == "member_ids":
                m_ups = [u for u in prior if u not in ("source_doc", "source")] or prior[:1]
                flds["member_ids"] = [f"${u}" for u in m_ups]
            else:
                flds[rf] = f"SKELETON-{rf.upper()}"
        if "upstream_ids" not in flds and sp.get("upstream_types"):
            ups = [u for u in (sp.get("upstream_types") or []) if u in prior]
            if ups:
                flds["upstream_ids"] = [f"${ups[0]}#S0001"]

        if val_smp:
            val_raw_body = ""
            v_art_rel = str(val_smp.get("artifact_rel") or "")
            if v_art_rel:
                vap = comp_dir / v_art_rel
                if vap.is_file() and not vap.is_symlink():
                    val_raw_body = _extract_artifact_features(vap.read_text("utf-8", errors="ignore"))["body"]
            if not val_raw_body.strip():
                val_raw_body = str(val_smp.get("body_preview") or "").strip()
            val_norm_body = re.sub(
                r"\[\[[A-Z][A-Za-z0-9]*-[A-Za-z0-9]+(?:#[A-Za-z0-9_-]+)?(?:\|[^\]]+)?\]\]",
                "验证集引用锚点",
                val_raw_body,
            ).strip()
            if "## S0001" in val_norm_body or not val_norm_body:
                parts = [val_norm_body] if val_norm_body else [f"## S0001 核心条款\n\n留出独立验证样本（{ot}）。"]
            else:
                parts = ["## S0001 核心条款\n\n" + val_norm_body]
        else:
            req_summary = ", ".join(req_fields_ot) if req_fields_ot else "title"
            parts = [
                f"## S0001 核心条款\n\n最小契约结构冒烟骨架（对象 `{ot}`，必填契约字段：`{req_summary}`，不含归纳业务正文）。"
            ]
            for sec in (must_map.get(ot) or []):
                if sec not in "\n\n".join(parts):
                    h_line = sec if sec.startswith("#") else f"## {sec}"
                    parts.append(f"{h_line}\n\n契约必含章节结构冒烟占位。")
            if sp.get("require_mermaid") and "```mermaid" not in "\n\n".join(parts):
                parts.append("## 状态流转图\n\n```mermaid\nflowchart LR\n    A[\"输入\"] --> B[\"核验通过\"]\n```")

        full_body = "\n\n".join(p for p in parts if p).strip() + "\n"
        if not val_smp:
            for fw in (forbid_map.get(ot) or []):
                if fw:
                    full_body = full_body.replace(fw, "合规占位项")
        v_sha = sha256_16(full_body.strip())

        pos_batch.append({"alias": f"${ot}", "type": ot, "set": flds, "body": full_body})
        val_ids.append(f"VAL-{ot}")
        val_hashes.append(v_sha)

        base_neg_set = {
            k: v for k, v in flds.items()
            if k not in ("upstream_ids", "member_ids")
        }
        need_up = ("upstream_ids" in req_fields_ot) or ("member_ids" in req_fields_ot)
        for sec in (must_map.get(ot) or [])[:2]:
            stripped_body = full_body.replace(sec, "## 已缺失章节")
            if sec not in stripped_body:
                neg_probes.append({
                    "name": f"{ot}_missing_required_section",
                    "object_type": ot,
                    "requires_aliases": need_up,
                    "template_set": dict(flds),
                    "standalone_set": dict(base_neg_set),
                    "body": stripped_body,
                    "reason": f"缺少伴游锁定必含内容：{sec}",
                })
        for fw in (forbid_map.get(ot) or [])[:2]:
            neg_probes.append({
                "name": f"{ot}_contains_forbidden_word",
                "object_type": ot,
                "requires_aliases": need_up,
                "template_set": dict(flds),
                "standalone_set": dict(base_neg_set),
                "body": full_body + f"\n补充违规占位：{fw}\n",
                "reason": f"包含伴游否决词：{fw}",
            })

    if not neg_probes and pos_batch:
        p0 = pos_batch[0]
        ot0 = str(p0["type"])
        flds0 = dict(p0["set"])
        base0 = {k: v for k, v in flds0.items() if k not in ("upstream_ids", "member_ids")}
        req0 = list((objs.get(ot0) or {}).get("required") or [])
        need_up0 = ("upstream_ids" in req0) or ("member_ids" in req0)
        neg_probes.append({
            "name": f"{ot0}_unreplaced_placeholder_violation",
            "object_type": ot0,
            "requires_aliases": need_up0,
            "template_set": dict(flds0),
            "standalone_set": dict(base0),
            "body": str(p0["body"]).rstrip() + "\n\n残留未替换模板占位符：TODO_REPLACE\n",
            "reason": "通用纯函数护栏违例：正文残留未替换占位符 TODO_REPLACE",
        })
        bad_st_flds = {**flds0, "status": "__invalid_status_probe__"}
        neg_probes.append({
            "name": f"{ot0}_illegal_status_violation",
            "object_type": ot0,
            "requires_aliases": need_up0,
            "template_set": bad_st_flds,
            "standalone_set": {**base0, "status": "__invalid_status_probe__"},
            "body": str(p0["body"]),
            "reason": "通用状态机违例：注入未声明非法状态 __invalid_status_probe__",
        })

    capped_neg = neg_probes[:8]
    adv_ids = [f"ADV-{idx_n + 1:02d}-{np['object_type']}" for idx_n, np in enumerate(capped_neg)]
    adv_hashes = [sha256_16(str(np.get("body") or "").strip()) for np in capped_neg]
    lt_batch: List[Dict[str, Any]] = []
    lt_hashes: List[str] = []
    lt_target_ot = next((o for o in reversed(order) if o != pkg_ot), (order[-1] if order else ""))
    for p_it in pos_batch:
        lt_set = dict(p_it["set"])
        lt_body = str(p_it["body"]).rstrip() + "\n\n长尾缺信息冲突边界批次核验记录。\n"
        if p_it["type"] == lt_target_ot:
            lt_set["open_questions"] = ["[provisional:待终门人工复核拍板] 上游附件缺失关键补充边界，暂按保守默认口径推进"]
        lt_sha = sha256_16(lt_body.strip())
        lt_hashes.append(lt_sha)
        lt_batch.append({"alias": p_it["alias"], "type": p_it["type"], "set": lt_set, "body": lt_body})

    return {
        "schema": "gewu.companion-golden-replay/2",
        "target_domain": bp["target_domain"],
        "validation_origin": validation_origin,
        "statistical_holdout_verified": statistical_holdout_verified,
        "must_sections_by_object": {k: list(v) for k, v in must_map.items() if v},
        "forbid_words_by_object": {k: list(v) for k, v in forbid_map.items() if v},
        "positive_batch": pos_batch,
        "target_statuses": target_statuses,
        "package_object": pkg_ot,
        "negative_probes": capped_neg,
        "buckets": {
            "induction": {
                "purpose": "rule_synthesis_only",
                "certify_scoring_forbidden": True,
                "sample_ids": induction_ids,
                "sample_hashes": induction_hashes,
                "body_hashes": induction_body_hashes,
            },
            "validation": {
                "purpose": "same_distribution_fpy",
                "certify_scoring_forbidden": False,
                "validation_origin": validation_origin,
                "statistical_holdout_verified": statistical_holdout_verified,
                "sample_ids": val_ids,
                "sample_hashes": val_hashes,
                "positive_batch": pos_batch,
            },
            "adversarial": {
                "purpose": "negative_counter_probes",
                "certify_scoring_forbidden": False,
                "sample_ids": adv_ids,
                "sample_hashes": adv_hashes,
                "negative_probes": capped_neg,
            },
            "long_tail": {
                "purpose": "missing_info_provisional_exit_block",
                "certify_scoring_forbidden": False,
                "sample_ids": [f"LTAIL-{o}" for o in order],
                "sample_hashes": lt_hashes,
                "provisional_carrier_type": lt_target_ot,
                "batch": lt_batch,
            },
        },
    }


def _write_companion_timeline_html(
    scope_root: Path,
    sess: Mapping[str, Any],
    episodes: Sequence[Mapping[str, Any]],
    bp: Mapping[str, Any],
) -> str:
    tmp_dir = scope_root / "S10-system/tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    out_p = tmp_dir / "companion-timeline.html"
    if out_p.exists() and out_p.is_symlink():
        raise KernelError("E_SYMLINK_REFUSED", "companion-timeline.html 禁止符号链接", halt=True)
    payload = {
        "target_domain": bp["target_domain"],
        "cli_alias": bp["cli_alias"],
        "title": bp["title"],
        "domain_tier": bp["domain_tier"],
        "uses_packs": bp["uses_packs"],
        "active_episode": sess.get("active_episode") or (episodes[-1]["episode_id"] if episodes else "EP-01"),
        "episodes": [
            {
                "episode_id": ep["episode_id"],
                "branch": ep["branch"],
                "title": ep["title"],
                "event_count": len(ep.get("events") or []),
                "events": [
                    {
                        "kind": e.get("kind"),
                        "stage": e.get("stage", ""),
                        "summary": str(e.get("summary") or e.get("title") or "")[:120],
                    }
                    for e in (ep.get("events") or [])[-20:]
                ],
            }
            for ep in episodes
        ],
        "objects": list((bp.get("objects") or {}).keys()),
        "gates": [{"id": g["id"], "name": g["name"]} for g in (bp.get("gates") or [])],
        "corrections_count": len(bp.get("corrections") or []),
        "pending_questions": bp.get("pending_questions") or [],
    }
    safe_json = json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c")
    html = (
        "<!doctype html>\n<html lang=\"zh-CN\">\n<head>\n<meta charset=\"utf-8\">\n"
        f"<title>{bp['target_domain']} · 伴游录制时间轴</title>\n"
        "<style>\n"
        "body{font-family:system-ui,'PingFang SC',sans-serif;margin:0;padding:24px;background:#f6f8fa;color:#1f2328}\n"
        ".hdr{background:#fff;border:1px solid #d0d7de;border-radius:10px;padding:16px 20px;margin-bottom:16px}\n"
        ".grid{display:grid;grid-template-columns:2fr 1fr;gap:16px}\n"
        ".card{background:#fff;border:1px solid #d0d7de;border-radius:10px;padding:16px;margin-bottom:12px}\n"
        ".tag{display:inline-block;padding:2px 8px;border-radius:12px;font-size:12px;background:#ddf4ff;color:#0969da;margin-right:6px}\n"
        ".ev{border-left:3px solid #0969da;padding:6px 10px;margin:8px 0;background:#f6f8fa;border-radius:0 6px 6px 0}\n"
        "</style>\n</head>\n<body>\n"
        "<div class=\"hdr\"><h2 id=\"t\"></h2><div id=\"meta\"></div></div>\n"
        "<div class=\"grid\"><div id=\"eps\"></div><div id=\"bp\"></div></div>\n"
        f"<script>const DATA={safe_json};\n"
        "document.getElementById('t').textContent=DATA.target_domain+' · '+DATA.title+'（伴游实时预览）';\n"
        "document.getElementById('meta').textContent='架构分档：'+DATA.domain_tier+' | 共享包：'+(DATA.uses_packs.join(', ')||'无')+' | 纠偏规则：'+DATA.corrections_count+' 条';\n"
        "const epsEl=document.getElementById('eps');\n"
        "DATA.episodes.forEach(ep=>{const d=document.createElement('div');d.className='card';const h=document.createElement('h3');h.textContent=ep.episode_id+' ['+ep.branch+'] '+ep.title;d.appendChild(h);"
        "ep.events.forEach(ev=>{const r=document.createElement('div');r.className='ev';r.textContent='['+ev.kind+'] '+(ev.stage?ev.stage+' · ':'')+ev.summary;d.appendChild(r);});epsEl.appendChild(d);});\n"
        "const bpEl=document.createElement('div');bpEl.className='card';bpEl.innerHTML='<h3>推断契约骨架</h3><p id=\"ob\"></p><p id=\"gt\"></p><p id=\"qs\"></p>';"
        "document.getElementById('bp').appendChild(bpEl);\n"
        "document.getElementById('ob').textContent='受控对象：'+DATA.objects.join(' -> ');\n"
        "document.getElementById('gt').textContent='阶段门禁：'+DATA.gates.map(g=>g.id+'('+g.name+')').join(' -> ');\n"
        "document.getElementById('qs').textContent='待决消歧选择题：'+DATA.pending_questions.length+' 题';\n"
        "</script>\n</body>\n</html>\n"
    )
    atomic_write_text(out_p, html)
    os.chmod(out_p, 0o644)
    return "S10-system/tmp/companion-timeline.html"


def _close_companion_workbenches(scope_root: Path) -> int:
    tmp_d = scope_root / "S10-system/tmp"
    closed = 0
    if tmp_d.is_dir() and not tmp_d.is_symlink():
        for wb_p in sorted(tmp_d.glob("wb-companion-*")):
            if wb_p.is_dir() and not wb_p.is_symlink():
                wb_j = wb_p / "workbench.json"
                if wb_j.is_file() and not wb_j.is_symlink():
                    try:
                        wb_j.unlink()
                        closed += 1
                    except OSError:
                        pass
    return closed


def _validate_companion_target(
    runtime: Any,
    engine_mod: Any,
    target_domain: str,
    explicit_alias: Optional[str],
    *,
    allow_existing_online: bool = False,
) -> Tuple[str, str]:
    if not target_domain or not re.fullmatch(r"[A-Z][A-Za-z0-9_-]{2,40}", target_domain):
        raise KernelError("E_INVALID_TARGET", "companion 须通过 --target 指定大驼峰业务域名（如 --target GewuAudit）")
    if target_domain == "GewuForge" or target_domain.casefold() in engine_mod._RESERVED_ALIASES:
        raise KernelError("E_FORBIDDEN_TARGET", f"禁止以母机自身或保留标识 '{target_domain}' 作为伴游造域目标")
    cli_alias = engine_mod._derive_alias(target_domain, explicit_alias)
    if not engine_mod._ALIAS_RE.fullmatch(cli_alias):
        raise KernelError("E_INVALID_ALIAS", f"非法命令别名 {cli_alias!r}")
    if cli_alias.casefold() in engine_mod._RESERVED_ALIASES:
        raise KernelError("E_FORBIDDEN_ALIAS", f"命令别名 {cli_alias!r} 为网关保留命令，禁止占用")

    skip_ws_dirs = {"GewuSpace", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs", "vendor", "instances", "build", "dist", "logs", "backups"}
    tgt_cf, al_cf = target_domain.casefold(), cli_alias.casefold()
    dis_cands = [
        p for p in (runtime.workspace_root / "GewuSpace/packages/disabled", runtime.workspace_root / "packages/disabled")
        if p.is_dir() and not p.is_symlink()
    ]
    for sroot_w in [runtime.workspace_root, *dis_cands]:
        if sroot_w.is_symlink():
            continue
        for sib in sorted(sroot_w.iterdir()):
            if not sib.is_dir() or sib.is_symlink() or sib.name.startswith(".") or sib.name in skip_ws_dirs:
                continue
            dmd_sib = sib / "DOMAIN.md"
            dy_sib = sib / "domain.yaml"
            raw_sib = dmd_sib.read_text("utf-8", errors="ignore") if (dmd_sib.is_file() and not dmd_sib.is_symlink()) else (dy_sib.read_text("utf-8", errors="ignore") if (dy_sib.is_file() and not dy_sib.is_symlink()) else "")
            if not raw_sib:
                continue
            m_did = re.search(r'^domain_id:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', raw_sib, flags=re.M)
            m_al = re.search(r'^cli_alias:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', raw_sib, flags=re.M)
            sib_did_cf = (m_did.group(1).strip() if m_did else sib.name).casefold()
            sib_al_cf = (m_al.group(1).strip() if m_al else sib.name.lower()).casefold()
            if sib_did_cf == tgt_cf:
                if allow_existing_online and m_al and not explicit_alias:
                    cli_alias = m_al.group(1).strip().lower()
                continue
            if al_cf in {sib_did_cf, sib.name.casefold(), sib_al_cf}:
                raise KernelError("E_ALIAS_CONFLICT", f"命令别名 {cli_alias!r} 与工作区域 '{sib.name}' 选择器冲突")
    return target_domain, cli_alias


def _synthesize_new_domain_in_lock(
    *,
    runtime: Any,
    engine_mod: Any,
    opts: Mapping[str, Any],
    bp: Mapping[str, Any],
    comp_dir: Path,
    forge_scope: str,
    actor: str,
    style_mod: Any,
    linter_mod: Any,
    substrate_dir: Path,
    store: IDStore,
    geng: GateEngine,
    scope_root: Path,
) -> Dict[str, Any]:
    target_domain = str(bp["target_domain"])
    cli_alias = str(bp["cli_alias"])
    domain_title = str(bp["title"])
    scope_prefix = str(bp["scope_prefix"])
    id_mode = str(bp["id_mode"])
    domain_tier = str(bp["domain_tier"])
    uses_packs = list(bp["uses_packs"])

    engine_mod._assert_scope_single_target(store, scope_root, target_domain)
    sb_id, final_sb_dir, sb_dir, is_overwrite = engine_mod._reserve_sandbox_dir(
        scope_root, opts.get("sandbox"), overwrite=bool(opts.get("overwrite")), target_domain=target_domain
    )
    old_sb_swap: Optional[Path] = None
    swapped_overwrite = False
    try:
        pkg_dir = sb_dir / "domain_pkg"
        trial_dir = sb_dir / "trial_data"
        (pkg_dir / "schema").mkdir(parents=True, exist_ok=True)
        (pkg_dir / "rubrics").mkdir(parents=True, exist_ok=True)
        (pkg_dir / "skills").mkdir(parents=True, exist_ok=True)
        (pkg_dir / "tools").mkdir(parents=True, exist_ok=True)
        (pkg_dir / "usecases").mkdir(parents=True, exist_ok=True)
        (trial_dir / "golden_replay").mkdir(parents=True, exist_ok=True)

        # 1) schema/{layout,meta,gates}.yaml + schema/rules.star
        used_pfxs_bp = {str(v.get("prefix") or "").upper() for v in (bp.get("objects") or {}).values() if isinstance(v, dict)}
        used_ots_bp = {str(k) for k in (bp.get("objects") or {}).keys()}
        da_pfx_bp = "RSLV" if "DEC" in used_pfxs_bp else "DEC"
        da_dt_bp = "question_resolution" if (da_pfx_bp != "DEC" or "decision" in used_ots_bp) else "decision"
        layout_doc: Dict[str, Any] = {
            "id_mode": id_mode,
            "scope_mode": "scoped_instance",
            "scope_prefix": scope_prefix,
            "strict_root_clean": True,
            "system_dir": "90-system",
            "cold_dir": "_inactive",
            "system_subdirs": ["assets", "decisions", "history/retired", "logs", "state", "tmp"],
            "snapshot_ignore_dirs": ["archives", "tmp"],
            "decision_archive": {"subdir": "decisions", "prefix": da_pfx_bp, "doc_type": da_dt_bp},
            "zones": {
                "00-index": {"kind": "projection"},
                "00-dropzone": {"kind": "staging", "on_ingest": "move", "report_in_status": True},
                "60-exports": {"kind": "output"},
            },
            "partitions": bp["partitions"],
        }
        meta_doc: Dict[str, Any] = {"strict_fields": True, "objects": bp["objects"]}
        gates_doc: Dict[str, Any] = {
            "autonomy_level": "A1",
            "enable_carried_pass": True,
            "max_rounds_before_escalate": 3,
            "gates": bp["gates"],
        }
        atomic_write_text(pkg_dir / "schema/layout.yaml", _dump_yaml(layout_doc))
        atomic_write_text(pkg_dir / "schema/meta.yaml", _dump_yaml(meta_doc))
        atomic_write_text(pkg_dir / "schema/gates.yaml", _dump_yaml(gates_doc))
        star_src = _build_star_rules(bp)
        atomic_write_text(pkg_dir / "schema/rules.star", star_src)

        # 2) De-materialized std-ops: only synthesize domain-specific assisted workbench probes
        sel_tools: List[str] = []
        assisted_probes: List[str] = []
        if domain_tier == "assisted":
            seen_th: Set[str] = set()
            for gap in (bp.get("capability_gaps") or [])[:4]:
                th = str(gap["tool_hint"])
                if th in seen_th or f"{th}.py" in sel_tools or f"{th}.py" in linter_mod.STD_OPS_TOOLS:
                    continue
                seen_th.add(th)
                p_fn = f"{th}.py"
                atomic_write_text(pkg_dir / "tools" / p_fn, _render_assisted_probe_py(th, str(gap["summary"])))
                sel_tools.append(p_fn)
                assisted_probes.append(p_fn)

        # 3) Domain-specific primary <alias>-playbook skill (generic skills de-materialized)
        std_skills: List[str] = []
        corrs = list(bp.get("corrections") or [])
        custom_notes = list(bp.get("custom_notes") or [])
        pack_tips = (
            f"2. **共享无状态算子协同**：先通过 `./gewu.command {cli_alias} tool workbench open --scope {scope_prefix}-0001 --title \"intake\"` 开启工作台，按需调用共享包 {', '.join(f'`packs/{p}`' for p in uses_packs)} 生成草稿后，统一经 `./gewu.command {cli_alias} put` 入账。\n"
            if uses_packs
            else f"2. **标准建卡入账**：先调 `./gewu.command {cli_alias} put --scope {scope_prefix}-0001 --type {bp['object_order'][0]} --template` 核对字段白名单，优先采用 `put --batch -` 原子落盘上下游卡片。\n"
        )
        corr_skill_lines = [f"- 纠偏铁律（`{c['object_type']}`）：{c['summary']}" for c in corrs[:5]]
        for cn in custom_notes[:2]:
            corr_skill_lines.append(f"- 拍板补充要求：{engine_mod._clean_opt_text(cn, 80)}")
        if not corr_skill_lines:
            corr_skill_lines.append("- 循证完整性：所有下游结论均须绑定清晰的上游锚点引用并保持章节完整。")

        pb_name = f"{cli_alias}-playbook"
        pb_md = (
            f"---\nname: {pb_name}\n"
            f"description: {domain_title}伴游凝结总控技能：覆盖冷启动分诊、阶段制卡、纠偏护栏自检与门禁盲审推进。\n---\n"
            f"# {domain_title}作业总控手册（{pb_name}）\n\n"
            "## 1. 标准推进流水线\n\n"
            f"1. **冷启动定位**：调用 `./gewu.command {cli_alias} status --scope {scope_prefix}-0001` 与 `query --usecase \"避坑\"` 确认当前门禁与存量卡片。\n"
            + pack_tips
            + f"3. **门禁盲审与签批**：逐道门禁执行 `./gewu.command {cli_alias} gate --scope {scope_prefix}-0001 --id <GateID> --mode review-pack --focused`，完成审阅与人类签批。\n\n"
            "## 2. 伴游实操纠偏红线\n\n"
            + "\n".join(corr_skill_lines)
            + "\n"
        )
        atomic_write_text(
            pkg_dir / "skills" / pb_name / "SKILL.md",
            engine_mod._format_and_assert_markdown(style_mod, pb_md, f"skills/{pb_name}/SKILL.md"),
        )

        # 4) Gate rubrics (<= 40 lines each)
        for g in bp["gates"]:
            gid = str(g["id"])
            g_objs = set(g.get("required_objects") or [])
            g_corrs = [c for c in corrs if c["object_type"] in g_objs]
            r_lines = [
                f"# {gid} 门禁审阅标准单：{g['name']}",
                "",
                f"1. **对象与状态完整性**：受控对象 {', '.join(f'`{o}`' for o in g['required_objects'])} 均已齐备并推进至准入状态，必填字段与上下游锚点引用无缺失。",
                "2. **纯函数护栏与反臆造核验**：全部卡片通过 `schema/rules.star` 进程内纯函数断言，正文零模板占位符残留、零宿主机绝对路径泄露。",
            ]
            for idx_c, gc in enumerate(g_corrs[:5], 3):
                r_lines.append(f"{idx_c}. **伴游纠偏专项核查**（`{gc['object_type']}`）：{gc['summary']}。")
            if not g_corrs:
                r_lines.append("3. **交付结构与反例边界**：章节脉络对齐黄金样本骨架，正反例边界与执行底线清晰可验。")
            r_rel = str(g["rubric"])
            atomic_write_text(
                pkg_dir / r_rel,
                engine_mod._format_and_assert_markdown(style_mod, "\n".join(r_lines) + "\n", r_rel),
            )

        # 5) DOMAIN.md, AGENTS.md & UC-01 companion usecase
        yaml_title = json.dumps(domain_title, ensure_ascii=False)[1:-1]
        packs_hdr = ("uses_packs: [" + ", ".join(f'"{p}"' for p in uses_packs) + "]\n") if uses_packs else ""
        flow_nodes = " --> ".join(f'{g["id"]}["{g["id"]} {g["name"]}"]' for g in bp["gates"])
        dom_md = (
            "---\n"
            'schema_version: "gewu.kernel/v3"\n'
            f'domain_id: "{target_domain}"\n'
            f'cli_alias: "{cli_alias}"\n'
            f'title: "{yaml_title}"\n'
            'workflow_topology: "stage_gate"\n'
            'default_authority: "interactive"\n'
            'autonomy_level: "A1"\n'
            f'domain_tier: "{domain_tier}"\n'
            + packs_hdr
            + "---\n"
            f"# {target_domain} · {domain_title}\n\n"
            "## 1. 领域定位与伴游凝结方法论\n\n"
            f"`{target_domain}` 由母机伴游录制（`forge companion`）基于真实业务输入、人工停顿拍板点、纠偏负约束与签收黄金交付物自动归纳凝结生成，运行于单层封存纯文件微内核。\n\n"
            f"```mermaid\nflowchart LR\n    {flow_nodes}\n```\n\n"
            "## 2. 开放机器词典与纯函数规则索引\n\n"
            "- `schema/layout.yaml`：按实例隔离的数据卷受控分区与根目录净空约束。\n"
            "- `schema/meta.yaml`：受控业务对象字段白名单、伴生槽位与有向状态转移表。\n"
            "- `schema/gates.yaml`：阶段门禁准入规则、覆盖率闭环与签批冻结策略。\n"
            "- `schema/rules.star`：伴游纠偏信号编译而成的微内核进程内 `starlark_lite` 纯函数断言。\n"
        )
        atomic_write_text(pkg_dir / "DOMAIN.md", engine_mod._format_and_assert_markdown(style_mod, dom_md, "DOMAIN.md"))
        _bp_comp_mod = engine_mod._load_local_module("forge_bp_compiler_comp", runtime.domain_root / "workshop/blueprint_compiler.py")
        atomic_write_text(pkg_dir / "blueprint.yaml", _bp_comp_mod.bootstrap_blueprint_from_existing_schema(pkg_dir))
        _bp_comp_mod.compile_domain_blueprint(pkg_dir, check_only=False)

        std_links = "、".join(f"[{sn}](skills/{sn}/SKILL.md)" for sn in std_skills)
        ag_md = (
            f"# {target_domain}（{domain_title}）\n\n"
            f"本域基于单层纯文件 `GewuKernel`（`domain_tier = {domain_tier}`）构建，提供结构化卡片建档、进程内 `starlark_lite` 纠偏规则校验、阶段门禁聚焦盲审与基线签批冻结。\n\n"
            "## 1. 安全边界与冷启动纪律\n\n"
            f"1. **冷启动先查进度与路书**：开工前先调用 `./gewu.command {cli_alias} status --scope {scope_prefix}-0001` 与 `./gewu.command {cli_alias} query --scope {scope_prefix}-0001 --usecase \"伴游\"`。\n"
            "2. **无状态草稿与原子入账**：盒外脚本严禁直写正式数据卷分区；一切格式转译、切片或草稿探针均在 `90-system/tmp/wb-*` 工作台执行后经 `put` 原子入账。\n"
            "3. **封存固件与零路径边界**：`runtime/` 为只读微内核，禁止手改；禁止绕过受控网关执行目录遍历或输出宿主机绝对物理路径。\n\n"
            "## 2. 高频标准命令\n\n"
            f"| 场景 | 标准命令（`./gewu.command {cli_alias} ...`） |\n"
            "| :--- | :--- |\n"
            f"| 查看门禁进度 | `status --scope {scope_prefix}-0001` |\n"
            f"| 批量原子建卡 | `put --scope {scope_prefix}-0001 --batch -` |\n"
            f"| 全文与路书检索 | `query --scope {scope_prefix}-0001 --text \"关键词\"` |\n"
            f"| 导出盲审材料包 | `gate --scope {scope_prefix}-0001 --id G1 --mode review-pack --focused` |\n\n"
            "## 3. 意图技能路由\n\n"
            f"- 业务总控与纠偏护栏：[{pb_name}](skills/{pb_name}/SKILL.md)\n"
            + (f"- 排版、图法、视图、路书、数据卷 Git 与诊断走查：{std_links}\n" if std_links else "")
        )
        atomic_write_text(pkg_dir / "AGENTS.md", engine_mod._format_and_assert_markdown(style_mod, ag_md, "AGENTS.md"))

        uc_rows: List[str] = []
        for c in corrs[:6]:
            b_txt = c["before"] or "缺少关键约束或章节不完整"
            a_txt = c["after"] or c["summary"]
            uc_rows.append(f"| `{c['object_type']}` · {b_txt} | {a_txt} |")
        if not uc_rows:
            uc_rows.append("| 未核对字段白名单直接写卡 | 先调 `put --template` 核对必填字段并遵循黄金样本章节结构 |")
        uc_body = (
            "# UC-01：伴游实操纠偏与黄金交付路书\n\n"
            "## 1. 适用场景\n\n"
            f"在 `{target_domain}`（{domain_title}）处理日常业务实例、编制阶段卡片与推进门禁审阅时使用。\n\n"
            "## 2. 伴游捕获常见偏差与标准做法\n\n"
            "| 历史偏差形态 | 伴游锁定标准做法 |\n"
            "| :--- | :--- |\n"
            + "\n".join(uc_rows)
            + "\n\n## 3. 最短执行路径\n\n"
            f"1. `./gewu.command {cli_alias} status --scope {scope_prefix}-0001`\n"
            f"2. `./gewu.command {cli_alias} put --scope {scope_prefix}-0001 --batch -`\n"
            f"3. `./gewu.command {cli_alias} gate --scope {scope_prefix}-0001 --id G1 --mode check`\n"
        )
        uc_norm = engine_mod._format_and_assert_markdown(style_mod, uc_body, "usecases/UC-01-companion-playbook.md")
        p_uc = subprocess.run(
            [
                sys.executable, "-I", "-X", "utf8", "-B", str(substrate_dir / "tool-catalog/usecase_store.py"),
                "upsert", "--domain-dir", str(pkg_dir), "--id", "UC-01-companion-playbook",
                "--title", "伴游实操纠偏与黄金交付路书", "--scenarios", "冷启动伴游避坑与黄金样本对齐",
                "--tags", "伴游,冷启动,避坑", "--by", actor, "--body-file", "-",
            ],
            input=uc_norm, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False,
        )
        if p_uc.returncode == 0 and (pkg_dir / "usecases/README.md").is_file():
            rd_t = (pkg_dir / "usecases/README.md").read_text("utf-8").replace("# domain_pkg 实战路书索引", f"# {target_domain} 实战路书索引", 1)
            atomic_write_text(pkg_dir / "usecases/README.md", engine_mod._format_and_assert_markdown(style_mod, rd_t, "usecases/README.md"))

        # 6) Golden replay manifest
        golden_mf = _build_golden_replay_manifest(bp, comp_dir)
        atomic_write_text(
            trial_dir / "golden_replay/golden-manifest.json",
            json.dumps(golden_mf, ensure_ascii=False, indent=2) + "\n",
        )

        # 7) Full static contract + tool AST lint + runtime injection
        engine_mod._assert_no_symlinks_in_tree(pkg_dir, f"伴游合成沙盘 G03-sandbox/{sb_id}/domain_pkg")
        target_cfg, lint_rep = load_and_lint_domain(pkg_dir, require_full_cartridge=True)
        if not lint_rep.ok:
            raise KernelError("E_COMPANION_SYNTH_LINT_FAILED", "伴游合成沙盘契约校验未通过：" + "; ".join(lint_rep.errors), extra={"lint_errors": lint_rep.errors})
        engine_mod._assert_target_binding(target_domain, target_cfg, explicit_alias=cli_alias, context=f"伴游沙盘 G03-sandbox/{sb_id}")
        tlint = linter_mod.lint_domain_tools_and_hooks(pkg_dir, run_help_probe=True)
        if not tlint["ok"]:
            raise KernelError("E_TOOL_LINT_FAILED", "伴游合成盒外工具 AST 校验未通过：" + "; ".join(tlint["errors"]), extra={"tool_lint_errors": tlint["errors"]})
        engine_mod._assert_naming_clarity(runtime, pkg_dir, context=f"伴游沙盘 G03-sandbox/{sb_id}")

        rt_manifest = engine_mod.inject_sealed_runtime(substrate_dir, pkg_dir, target_cfg)
        launcher = pkg_dir / "gewu"
        atomic_write_text(launcher, engine_mod.DOMAIN_LAUNCHER_STUB)
        os.chmod(launcher, 0o755)

        gate_chain_md = " -> ".join(f"`{g['id']}`" for g in bp["gates"])
        sb_readme = (
            f"# {target_domain} 伴游凝结沙盘草案（轮次 {sb_id}）\n\n"
            f"> [!abstract] 由 `forge companion synthesize` 聚合 `{bp['episodes_count']}` 集伴游实操轨迹（共 `{bp['events_count']}` 条事件、`{len(corrs)}` 条纠偏规则）自动编译生成。\n\n"
            "## 1. 凝结契约概览\n\n"
            f"- 架构分档：`{domain_tier}`（随包共享技能：{', '.join(f'`{p}`' for p in uses_packs) if uses_packs else '无'}）\n"
            f"- 受控对象：{', '.join(f'`{o}`' for o in bp['object_order'])}\n"
            f"- 阶段门禁：{gate_chain_md}\n"
            f"- 黄金重放样本：正例卡片 `{len(golden_mf['positive_batch'])}` 张，纠偏反例探针 `{len(golden_mf['negative_probes'])}` 条\n"
        )
        atomic_write_text(sb_dir / "README.md", engine_mod._format_and_assert_markdown(style_mod, sb_readme, f"G03-sandbox/{sb_id}/README.md"))
        engine_mod._write_sandbox_state(sb_dir, "ready", target_domain=target_domain)

        # 8) Archive cold ledger cards (G01-discussion & G02-mof)
        existing = store.scan_cards()
        pre_mof = engine_mod._pick_active_mof(existing, target_domain)
        if pre_mof is not None and pre_mof.meta.get("frozen_by_package") == "GATE-G04":
            engine_mod.verify_kernel_admin_if_initialized(runtime.workspace_root, ipc_mode=bool(getattr(runtime, "_ipc_mode", False)), consume_once=True, domain_root=runtime.domain_root)
            geng.reopen_revision("G04", by=actor, note=f"companion synthesize sandbox {sb_id}")
            existing = store.scan_cards()
            pre_mof = existing.get(pre_mof.id)

        disc_id = next(f"dom-{i:04d}" for i in range(1, 10000) if f"dom-{i:04d}" not in existing)
        corr_md_lines = "\n".join(f"- `{c['object_type']}`（`{c['rule_kind']}`）：{c['summary']}" for c in corrs[:8]) or "- 未发生额外人工否决，按标准黄金样本骨架收敛"
        disc_raw = (
            f"# {disc_id} · {target_domain} 伴游实操归纳与契约凝结（轮次 {sb_id}）\n\n"
            f"> [!abstract] 基于 `{bp['episodes_count']}` 集真实业务带跑轨迹自动归纳对象拓扑、门禁停顿点与 `schema/rules.star` 纯函数护栏。\n\n"
            "## 1. 伴游信号统计\n\n"
            f"- 伴游分支：{', '.join(f'`{b}`' for b in bp['branches'])}\n"
            f"- 输入模态：{', '.join(f'`{m}`' for m in bp['modalities']) if bp['modalities'] else '结构化交互输入'}\n"
            f"- 选配共享技能包：{', '.join(f'`{p}`' for p in uses_packs) if uses_packs else '无'}\n\n"
            "## 2. 纠偏负约束与编译映射\n\n"
            f"{corr_md_lines}\n"
        )
        disc_body = engine_mod._format_and_assert_markdown(style_mod, disc_raw, f"G01-discussion/{disc_id}.md")

        gflow_mof = " --> ".join(f'{g["id"]}["{g["id"]}"]' for g in bp["gates"])
        batch_forge: List[Dict[str, Any]] = [
            {
                "id": disc_id,
                "type": "discussion",
                "set": {"title": f"{target_domain} 伴游实操归纳与契约凝结（轮次 {sb_id}）", "category": "domain", "status": "converged", "target_domain": target_domain},
                "body": disc_body,
            }
        ]
        if pre_mof is None:
            mof_id = next(f"mof-{i:04d}" for i in range(1, 10000) if f"mof-{i:04d}" not in existing)
            mof_raw = (
                f"# {mof_id} · {target_domain} 伴游凝结特性议案\n\n"
                f"> [!abstract] 由伴游录制自动生成的 `{target_domain}` 声明式造域议案。\n\n"
                "## 1. 阶段门禁拓扑\n\n"
                f"```mermaid\nflowchart LR\n    {gflow_mof}\n```\n\n"
                "## 2. 关联伴游归纳与沙盘双链\n\n"
                f"- 伴游归纳讨论：[[{disc_id}]]\n"
                f"- 关联隔离沙盘：[[G03-sandbox/{sb_id}/README]]\n"
            )
            batch_forge.append({
                "id": mof_id,
                "type": "mof",
                "set": {
                    "title": f"{target_domain} 伴游凝结特性议案",
                    "status": "linted",
                    "target_domain": target_domain,
                    "target_alias": cli_alias,
                    "template_family": "companion-synthesized",
                    "active_sandbox": sb_id,
                    "tools_selected": sel_tools,
                    "hooks_selected": [],
                    "upstream_ids": [disc_id],
                },
                "body": engine_mod._format_and_assert_markdown(style_mod, mof_raw, f"G02-mof/{mof_id}.md"),
            })
        else:
            mof_id = pre_mof.id
            up_ids = list(dict.fromkeys([*(pre_mof.meta.get("upstream_ids") or []), disc_id]))
            line_add = f"- 伴游重凝结（轮次 {sb_id}）：[[{disc_id}]] 驱动沙盘 [[G03-sandbox/{sb_id}/README]]"
            new_mof_b = (pre_mof.body.rstrip() + f"\n{line_add}\n") if f"G03-sandbox/{sb_id}/README" not in pre_mof.body else pre_mof.body
            batch_forge.append({
                "id": mof_id,
                "type": "mof",
                "set": {
                    "status": "linted",
                    "active_sandbox": sb_id,
                    "tools_selected": sel_tools,
                    "hooks_selected": [],
                    "upstream_ids": up_ids,
                },
                "body": engine_mod._format_and_assert_markdown(style_mod, new_mof_b, f"G02-mof/{mof_id}.md"),
            })

        if is_overwrite:
            old_sb_swap = final_sb_dir.parent / f".sb-old-{sb_id}-{secrets.token_hex(3)}"
            final_sb_dir.rename(old_sb_swap)
            sb_dir.rename(final_sb_dir)
            swapped_overwrite = True

        store.put_batch(batch_forge, actor=actor)
        _close_companion_workbenches(scope_root)
        engine_mod._refresh_forge_index(style_mod, scope_root, target_domain, store)
        engine_mod._sync_workshop_gate(geng, store, "G01", actor=actor, passed=True)
        engine_mod._sync_workshop_gate(geng, store, "G02", actor=actor, passed=True)
        engine_mod._sync_workshop_gate(geng, store, "G03", actor=actor, passed=False)
        if old_sb_swap is not None and old_sb_swap.exists():
            shutil.rmtree(old_sb_swap, ignore_errors=True)
    except BaseException as exc:
        if swapped_overwrite and old_sb_swap is not None and old_sb_swap.exists():
            if final_sb_dir.exists():
                shutil.rmtree(final_sb_dir, ignore_errors=True)
            try:
                old_sb_swap.rename(final_sb_dir)
            except OSError:
                pass
        else:
            engine_mod._cleanup_failed_sandbox(final_sb_dir, sb_dir, is_overwrite=is_overwrite, target_domain=target_domain, reason=str(exc))
        raise

    return {
        "mode": "new_domain",
        "sandbox_id": sb_id,
        "discussion_id": disc_id,
        "mof_id": mof_id,
        "domain_tier": domain_tier,
        "uses_packs": uses_packs,
        "objects": list(bp["object_order"]),
        "gates": [g["id"] for g in bp["gates"]],
        "assisted_probes": assisted_probes,
        "golden_positive_cards": len(golden_mf["positive_batch"]),
        "golden_negative_probes": len(golden_mf["negative_probes"]),
        "substrate_version": rt_manifest["substrate_version"],
    }


def _evolve_existing_domain_in_lock(
    *,
    runtime: Any,
    engine_mod: Any,
    opts: Mapping[str, Any],
    bp: Mapping[str, Any],
    comp_dir: Path,
    forge_scope: str,
    actor: str,
    style_mod: Any,
    linter_mod: Any,
    substrate_dir: Path,
    store: IDStore,
    geng: GateEngine,
    scope_root: Path,
) -> Dict[str, Any]:
    target_domain = str(bp["target_domain"])
    engine_mod._assert_scope_single_target(store, scope_root, target_domain)
    sb_cands = engine_mod._list_ready_sandboxes(scope_root)
    base_sb_id = ""
    if opts.get("from_sandbox"):
        base_sb_id = engine_mod._latest_sandbox_id(scope_root, opts["from_sandbox"])
        src_pkg_dir = engine_mod._resolve_sandbox_dir(scope_root, base_sb_id) / "domain_pkg"
    elif sb_cands:
        base_sb_id = sb_cands[-1]
        src_pkg_dir = engine_mod._resolve_sandbox_dir(scope_root, base_sb_id) / "domain_pkg"
    else:
        src_pkg_dir = assert_within_fence(runtime.workspace_root, runtime.workspace_root / target_domain)
    if not (src_pkg_dir / "DOMAIN.md").is_file():
        raise KernelError(
            "E_EVOLVE_BASE_MISSING",
            f"未找到 {target_domain} 的基准沙盘或在线 DOMAIN.md 域包，无法执行 --evolve（全新造域请去掉 --evolve）",
            recovery=["forge", "companion", "synthesize", "--target", target_domain],
        )
    engine_mod._assert_no_symlinks_in_tree(src_pkg_dir, f"{target_domain} 伴游演进基准目录")
    base_cfg, base_rep = load_and_lint_domain(src_pkg_dir, require_full_cartridge=True)
    if not base_rep.ok:
        raise KernelError("E_EVOLVE_BASE_INVALID", "演进基准契约存在错误：" + "; ".join(base_rep.errors[:3]))

    cli_alias = str(base_cfg["cli_alias"])
    next_sb_id, final_sb_dir, next_sb_dir, is_overwrite = engine_mod._reserve_sandbox_dir(
        scope_root,
        opts.get("sandbox"),
        overwrite=bool(opts.get("overwrite")),
        min_after=(base_sb_id if not opts.get("sandbox") else ""),
        target_domain=target_domain,
    )
    old_sb_swap: Optional[Path] = None
    swapped_overwrite = False
    applied_changes: List[str] = []
    try:
        new_pkg_dir = next_sb_dir / "domain_pkg"
        new_trial_dir = next_sb_dir / "trial_data"
        shutil.copytree(src_pkg_dir, new_pkg_dir, ignore=engine_mod._ignore_cleanroom, symlinks=False)
        (new_trial_dir / "golden_replay").mkdir(parents=True, exist_ok=True)

        # 1) Merge uses_packs & domain_tier in DOMAIN.md
        dmd_p = new_pkg_dir / "DOMAIN.md"
        dmd_raw = dmd_p.read_text("utf-8").replace("\r\n", "\n")
        end_fm = dmd_raw.find("\n---\n", 4)
        fm_txt, body_txt = dmd_raw[4:end_fm], dmd_raw[end_fm + 5 :]
        merged_packs = list(dict.fromkeys([*(base_cfg.get("uses_packs") or []), *(bp.get("uses_packs") or [])]))
        eff_tier = "assisted" if (base_cfg.get("domain_tier") == "assisted" or bp.get("domain_tier") == "assisted") else "declarative"
        if merged_packs != list(base_cfg.get("uses_packs") or []):
            pline = "uses_packs: [" + ", ".join(f'"{x}"' for x in merged_packs) + "]"
            if re.search(r"^uses_packs\s*:", fm_txt, re.M):
                fm_txt = re.sub(r"^uses_packs\s*:.*$", pline, fm_txt, count=1, flags=re.M)
            else:
                fm_txt = fm_txt.rstrip() + "\n" + pline
            applied_changes.append(f"DOMAIN.md: 合并共享技能包 {merged_packs}")
        if eff_tier != base_cfg.get("domain_tier", "declarative"):
            if re.search(r"^domain_tier\s*:", fm_txt, re.M):
                fm_txt = re.sub(r"^domain_tier\s*:.*$", f'domain_tier: "{eff_tier}"', fm_txt, count=1, flags=re.M)
            else:
                fm_txt = fm_txt.rstrip() + f'\ndomain_tier: "{eff_tier}"'
            applied_changes.append(f"DOMAIN.md: 切换架构分档至 {eff_tier}")
        atomic_write_text(dmd_p, f"---\n{fm_txt.strip()}\n---\n{body_txt}")

        if eff_tier == "assisted":
            (new_pkg_dir / "tools").mkdir(parents=True, exist_ok=True)
            for gap in (bp.get("capability_gaps") or [])[:2]:
                p_fn = f"{gap['tool_hint']}.py"
                if p_fn not in linter_mod.STD_OPS_TOOLS and not (new_pkg_dir / "tools" / p_fn).is_file():
                    atomic_write_text(new_pkg_dir / "tools" / p_fn, _render_assisted_probe_py(str(gap["tool_hint"]), str(gap["summary"])))
                    applied_changes.append(f"tools/{p_fn}: 新增无状态工作台探针")

        # 2) Incrementally merge new optional fields into schema/meta.yaml (preserving 100% backward compatibility)
        meta_p = new_pkg_dir / "schema/meta.yaml"
        meta_doc = parse_yaml_text(meta_p.read_text("utf-8"))
        base_objs = meta_doc.get("objects") if isinstance(meta_doc.get("objects"), dict) else {}
        base_obj_names = list(base_objs.keys())
        fallback_ot = next((o for o in reversed(base_obj_names) if (base_objs[o] or {}).get("role") != "package"), base_obj_names[-1])
        meta_mutated = False
        for bp_ot, bp_osp in (bp.get("objects") or {}).items():
            tgt_ot = bp_ot if bp_ot in base_objs else fallback_ot
            bsp = base_objs.get(tgt_ot)
            if not isinstance(bsp, dict):
                continue
            existing_f = set(bsp.get("required") or []) | set(bsp.get("required_fields") or []) | set(bsp.get("optional") or []) | set(bsp.get("optional_fields") or [])
            opt_key = "optional" if ("optional" in bsp or "optional_fields" not in bsp) else "optional_fields"
            cur_opt = list(bsp.get(opt_key) or [])
            for cand_f in [*(bp_osp.get("required") or []), *(bp_osp.get("optional") or [])]:
                if cand_f in ("title", "upstream_ids", "member_ids", "source_kind", "branch_mode"):
                    continue
                if cand_f not in existing_f and cand_f not in cur_opt:
                    cur_opt.append(cand_f)
                    meta_mutated = True
                    applied_changes.append(f"schema/meta.yaml: 对象 {tgt_ot} 增量扩展可选字段 {cand_f}")
            bsp[opt_key] = cur_opt
        if meta_mutated:
            new_meta_txt = _dump_yaml(meta_doc)
            if len(new_meta_txt.splitlines()) <= 240:
                atomic_write_text(meta_p, new_meta_txt)

        # 3) Incrementally merge new correction forbid_words / must_contain into schema/rules.star
        star_p = new_pkg_dir / "schema/rules.star"
        cur_star = star_p.read_text("utf-8") if star_p.is_file() else '"""Incremental starlark_lite ruleset."""\n'
        evolved_must: Dict[str, List[str]] = {}
        evolved_forbid: Dict[str, List[str]] = {}
        neg_probes_ev: List[Dict[str, Any]] = []
        for c in (bp.get("corrections") or []):
            raw_ot = str(c.get("object_type") or "")
            tgt_ot = raw_ot if raw_ot in base_objs else fallback_ot
            for mc in (c.get("must_contain") or []):
                if mc and mc not in cur_star:
                    evolved_must.setdefault(tgt_ot, []).append(mc)
            for fw in (c.get("forbid_words") or []):
                if fw and fw not in cur_star:
                    evolved_forbid.setdefault(tgt_ot, []).append(fw)
        if evolved_must or evolved_forbid:
            add_star_lines: List[str] = []
            for tgt_ot in sorted(set(evolved_must) | set(evolved_forbid)):
                fn_hdr = f"def invariant_{tgt_ot}(card):"
                checks_to_add: List[str] = []
                for mc in evolved_must.get(tgt_ot, [])[:3]:
                    checks_to_add.append(f"    check({json.dumps(mc, ensure_ascii=False)} in card.body, msg={json.dumps(f'{tgt_ot} 正文缺少伴游新增支线必含结构：{mc}', ensure_ascii=False)}, blame=[card.id])")
                for fw in evolved_forbid.get(tgt_ot, [])[:3]:
                    checks_to_add.append(f"    check({json.dumps(fw, ensure_ascii=False)} not in card.body, msg={json.dumps(f'{tgt_ot} 正文禁止出现伴游否决词：{fw}', ensure_ascii=False)}, blame=[card.id])")
                    neg_probes_ev.append({
                        "name": f"{tgt_ot}_evolved_forbid_word",
                        "object_type": tgt_ot,
                        "requires_aliases": True,
                        "template_set": {"title": f"{tgt_ot} 违规反例"},
                        "standalone_set": {"title": f"{tgt_ot} 违规反例"},
                        "body": f"## S0001 核心条款\n\n包含伴游演进否决词：{fw}\n",
                        "reason": f"包含伴游否决词：{fw}",
                    })
                if fn_hdr in cur_star:
                    idx_fn = cur_star.index(fn_hdr) + len(fn_hdr)
                    cur_star = cur_star[:idx_fn] + "\n" + "\n".join(checks_to_add) + cur_star[idx_fn:]
                else:
                    add_star_lines.append(fn_hdr)
                    add_star_lines.extend(checks_to_add)
                    add_star_lines.append("")
            cand_star = (cur_star.rstrip() + ("\n\n" + "\n".join(add_star_lines) if add_star_lines else "")).rstrip() + "\n"
            if len(cand_star.splitlines()) <= 300:
                compile_and_check_starlark(cand_star)
                atomic_write_text(star_p, cand_star)
                applied_changes.append("schema/rules.star: 合入伴游新增支线纠偏纯函数断言")

        # 4) Update terminal gate rubric & UC-91 branch playbook
        corr_bullets = [f"伴游支线纠偏（{c['stage']}）：{c['summary']}" for c in (bp.get("corrections") or [])[:4]]
        gates_list = list(base_cfg.get("gates") or [])
        if corr_bullets and gates_list:
            term_rub = str((gates_list[-1] or {}).get("rubric") or "")
            if term_rub and (new_pkg_dir / term_rub).is_file():
                up_r = engine_mod._upsert_markdown_bullets(new_pkg_dir / term_rub, "伴游新支线补充", corr_bullets, max_lines=38, style_mod=style_mod, label=term_rub)
                if up_r["applied"]:
                    applied_changes.append(f"{term_rub}: 增补伴游新支线核查细则")

        _bp_ev_mod = engine_mod._load_local_module("forge_bp_compiler_evolve", runtime.domain_root / "workshop/blueprint_compiler.py")
        atomic_write_text(new_pkg_dir / "blueprint.yaml", _bp_ev_mod.bootstrap_blueprint_from_existing_schema(new_pkg_dir))
        _bp_ev_mod.compile_domain_blueprint(new_pkg_dir, check_only=False)
        if (substrate_dir / "tool-catalog/usecase_store.py").is_file():
            uc_md = (
                "# UC-91：伴游增量业务支线实操路书\n\n"
                "## 1. 适用场景\n\n"
                f"处理 `{target_domain}` 新增伴游分支（{', '.join(bp['branches'])}）业务单时使用。\n\n"
                "## 2. 新增支线纠偏要点\n\n"
                + ("\n".join(f"- {b}" for b in corr_bullets) if corr_bullets else "- 按增量扩展可选字段填写分支专有信息。")
                + "\n"
            )
            uc_norm = engine_mod._format_and_assert_markdown(style_mod, uc_md, "usecases/UC-91-companion-branch.md")
            p_uc = subprocess.run(
                [
                    sys.executable, "-I", "-X", "utf8", "-B", str(substrate_dir / "tool-catalog/usecase_store.py"),
                    "upsert", "--domain-dir", str(new_pkg_dir), "--id", "UC-91-companion-branch",
                    "--title", "伴游增量业务支线实操路书", "--scenarios", "新增业务分支制卡与门禁核验",
                    "--tags", "伴游,分支,演进", "--by", actor, "--body-file", "-",
                ],
                input=uc_norm, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False,
            )
            if p_uc.returncode == 0:
                if (new_pkg_dir / "usecases/README.md").is_file():
                    rd_t = (new_pkg_dir / "usecases/README.md").read_text("utf-8").replace("# domain_pkg 实战路书索引", f"# {target_domain} 实战路书索引", 1)
                    atomic_write_text(new_pkg_dir / "usecases/README.md", engine_mod._format_and_assert_markdown(style_mod, rd_t, "usecases/README.md"))
                applied_changes.append("usecases/UC-91-companion-branch.md: 沉淀增量支线路书")

        base_gmf: Dict[str, Any] = {}
        if base_sb_id:
            base_gp = engine_mod._resolve_sandbox_dir(scope_root, base_sb_id) / "trial_data/golden_replay/golden-manifest.json"
            if base_gp.is_file() and not base_gp.is_symlink():
                base_gmf = _read_json_obj(base_gp)
        merged_must = {k: list(v) for k, v in (base_gmf.get("must_sections_by_object") or {}).items()}
        for k, vals in evolved_must.items():
            cur_l = merged_must.setdefault(k, [])
            for x in vals:
                if x not in cur_l:
                    cur_l.append(x)
        merged_forbid = {k: list(v) for k, v in (base_gmf.get("forbid_words_by_object") or {}).items()}
        for k, vals in evolved_forbid.items():
            cur_l = merged_forbid.setdefault(k, [])
            for x in vals:
                if x not in cur_l:
                    cur_l.append(x)
        merged_neg = [*(base_gmf.get("negative_probes") or []), *neg_probes_ev][:8]
        if base_gmf or merged_must or merged_neg:
            ev_buckets = dict(base_gmf.get("buckets") or {})
            if "adversarial" in ev_buckets and isinstance(ev_buckets["adversarial"], dict):
                ev_buckets["adversarial"] = {
                    **ev_buckets["adversarial"],
                    "sample_ids": [f"ADV-{idx_n + 1:02d}-{np.get('object_type', 'obj')}" for idx_n, np in enumerate(merged_neg)],
                    "sample_hashes": [sha256_16(str(np.get("body") or "")) for np in merged_neg],
                    "negative_probes": merged_neg,
                }
            atomic_write_text(
                new_trial_dir / "golden_replay/golden-manifest.json",
                json.dumps({
                    "schema": str(base_gmf.get("schema") or "gewu.companion-golden-replay/2"),
                    "target_domain": target_domain,
                    "must_sections_by_object": merged_must,
                    "forbid_words_by_object": merged_forbid,
                    "positive_batch": list(base_gmf.get("positive_batch") or []),
                    "target_statuses": dict(base_gmf.get("target_statuses") or {}),
                    "package_object": str(base_gmf.get("package_object") or ""),
                    "negative_probes": merged_neg,
                    **({"buckets": ev_buckets} if ev_buckets else {}),
                }, ensure_ascii=False, indent=2) + "\n",
            )

        engine_mod._assert_no_symlinks_in_tree(new_pkg_dir, f"伴游演进沙盘 G03-sandbox/{next_sb_id}/domain_pkg")
        new_cfg, new_rep = load_and_lint_domain(new_pkg_dir, require_full_cartridge=True)
        if not new_rep.ok:
            raise KernelError("E_COMPANION_EVOLVE_LINT_FAILED", "伴游演进后契约校验未通过：" + "; ".join(new_rep.errors))
        tlint = linter_mod.lint_domain_tools_and_hooks(new_pkg_dir, run_help_probe=True)
        if not tlint["ok"]:
            raise KernelError("E_TOOL_LINT_FAILED", "伴游演进后盒外工具 AST 校验未通过：" + "; ".join(tlint["errors"]))
        engine_mod._assert_naming_clarity(runtime, new_pkg_dir, context=f"伴游演进沙盘 G03-sandbox/{next_sb_id}")

        rt_manifest = engine_mod.inject_sealed_runtime(substrate_dir, new_pkg_dir, new_cfg)
        launcher = new_pkg_dir / "gewu"
        atomic_write_text(launcher, engine_mod.DOMAIN_LAUNCHER_STUB)
        os.chmod(launcher, 0o755)

        chg_md = "\n".join(f"- {c}" for c in applied_changes) or "- 已同步最新微内核与伴游分支台账"
        sb_readme = (
            f"# {target_domain} 伴游支线演进沙盘草案（轮次 {next_sb_id}）\n\n"
            f"> [!abstract] 基于基准 `{base_sb_id or 'online'}` 合入伴游增量业务支线录制结果。\n\n"
            "## 1. 本轮增量变更明细\n\n"
            f"{chg_md}\n"
        )
        atomic_write_text(next_sb_dir / "README.md", engine_mod._format_and_assert_markdown(style_mod, sb_readme, f"G03-sandbox/{next_sb_id}/README.md"))
        engine_mod._write_sandbox_state(next_sb_dir, "ready", target_domain=target_domain)

        existing = store.scan_cards()
        mof_card = engine_mod._pick_active_mof(existing, target_domain)
        if mof_card is not None and mof_card.meta.get("frozen_by_package") == "GATE-G04":
            engine_mod.verify_kernel_admin_if_initialized(runtime.workspace_root, ipc_mode=bool(getattr(runtime, "_ipc_mode", False)), consume_once=True, domain_root=runtime.domain_root)
            geng.reopen_revision("G04", by=actor, note=f"companion evolve sandbox {next_sb_id}")
            existing = store.scan_cards()
            mof_card = existing.get(mof_card.id)

        disc_id = next(f"dom-{i:04d}" for i in range(1, 10000) if f"dom-{i:04d}" not in existing)
        disc_body = engine_mod._format_and_assert_markdown(
            style_mod,
            f"# {disc_id} · {target_domain} 伴游增量支线归纳（轮次 {next_sb_id}）\n\n"
            f"> [!abstract] 基于伴游新支线录制演进沙盘 `G03-sandbox/{next_sb_id}`。\n\n"
            f"## 1. 增量落盘明细\n\n{chg_md}\n",
            f"G01-discussion/{disc_id}.md",
        )
        sel_tools = sorted(p.name for p in (new_pkg_dir / "tools").glob("*.py")) if (new_pkg_dir / "tools").is_dir() else []
        sel_hooks = sorted(p.name for p in (new_pkg_dir / "hooks").glob("*.py")) if (new_pkg_dir / "hooks").is_dir() else []
        batch_forge: List[Dict[str, Any]] = [
            {"id": disc_id, "type": "discussion", "set": {"title": f"{target_domain} 伴游增量支线归纳（轮次 {next_sb_id}）", "category": "schema", "status": "converged", "target_domain": target_domain}, "body": disc_body}
        ]
        if mof_card is None:
            mof_id = next(f"mof-{i:04d}" for i in range(1, 10000) if f"mof-{i:04d}" not in existing)
            gflow = " --> ".join(f'{g}["{g}"]' for g in new_rep.gate_order)
            mof_raw = (
                f"# {mof_id} · {target_domain} 伴游支线演进议案\n\n"
                f"> [!abstract] 存量域 `{target_domain}` 伴游增量支线演进议案。\n\n"
                f"## 1. 阶段门禁拓扑\n\n```mermaid\nflowchart LR\n    {gflow}\n```\n\n"
                f"## 2. 关联讨论与沙盘\n\n- 支线归纳：[[{disc_id}]]\n- 关联沙盘：[[G03-sandbox/{next_sb_id}/README]]\n"
            )
            batch_forge.append({
                "id": mof_id, "type": "mof",
                "set": {"title": f"{target_domain} 伴游支线演进议案", "status": "linted", "target_domain": target_domain, "target_alias": cli_alias, "template_family": "companion-evolved", "active_sandbox": next_sb_id, "tools_selected": sel_tools, "hooks_selected": sel_hooks, "upstream_ids": [disc_id]},
                "body": engine_mod._format_and_assert_markdown(style_mod, mof_raw, f"G02-mof/{mof_id}.md"),
            })
        else:
            mof_id = mof_card.id
            up_ids = list(dict.fromkeys([*(mof_card.meta.get("upstream_ids") or []), disc_id]))
            new_mof_b = mof_card.body.rstrip() + f"\n- 伴游支线演进（轮次 {next_sb_id}）：[[{disc_id}]] 驱动沙盘 [[G03-sandbox/{next_sb_id}/README]]\n"
            batch_forge.append({
                "id": mof_id, "type": "mof",
                "set": {"status": "linted", "active_sandbox": next_sb_id, "tools_selected": sel_tools, "hooks_selected": sel_hooks, "upstream_ids": up_ids},
                "body": engine_mod._format_and_assert_markdown(style_mod, new_mof_b, f"G02-mof/{mof_id}.md"),
            })

        if is_overwrite:
            old_sb_swap = final_sb_dir.parent / f".sb-old-{next_sb_id}-{secrets.token_hex(3)}"
            final_sb_dir.rename(old_sb_swap)
            next_sb_dir.rename(final_sb_dir)
            swapped_overwrite = True

        store.put_batch(batch_forge, actor=actor)
        _close_companion_workbenches(scope_root)
        engine_mod._refresh_forge_index(style_mod, scope_root, target_domain, store)
        engine_mod._sync_workshop_gate(geng, store, "G01", actor=actor, passed=True)
        engine_mod._sync_workshop_gate(geng, store, "G02", actor=actor, passed=True)
        engine_mod._sync_workshop_gate(geng, store, "G03", actor=actor, passed=False)
        if old_sb_swap is not None and old_sb_swap.exists():
            shutil.rmtree(old_sb_swap, ignore_errors=True)
    except BaseException as exc:
        if swapped_overwrite and old_sb_swap is not None and old_sb_swap.exists():
            if final_sb_dir.exists():
                shutil.rmtree(final_sb_dir, ignore_errors=True)
            try:
                old_sb_swap.rename(final_sb_dir)
            except OSError:
                pass
        else:
            engine_mod._cleanup_failed_sandbox(final_sb_dir, next_sb_dir, is_overwrite=is_overwrite, target_domain=target_domain, reason=str(exc))
        raise

    return {
        "mode": "evolve_existing",
        "base_sandbox_id": base_sb_id or "online",
        "sandbox_id": next_sb_id,
        "discussion_id": disc_id,
        "mof_id": mof_id,
        "domain_tier": eff_tier,
        "uses_packs": merged_packs,
        "objects": list(new_cfg["objects"].keys()),
        "gates": list(new_rep.gate_order),
        "applied_changes": applied_changes,
        "substrate_version": rt_manifest["substrate_version"],
    }


def cmd_companion(*, runtime: Any, engine_mod: Any, argv: Sequence[str], stdin_text: str = "") -> Dict[str, Any]:
    sub, opts = _parse_companion_argv(argv)
    if sub == "help":
        return {"ok": True, "command": "companion", "subcommands": ["start", "record", "status", "answer", "synthesize"], **opts}

    mm_env = str(opts.get("mount_mode") or os.environ.get("GEWU_MOUNT_MODE") or "rw").strip().lower()
    if mm_env not in ("rw", "ro", "shadow-rw"):
        raise KernelError("E_INVALID_MOUNT_MODE", f"非法挂载模式 '{mm_env}'")
    if mm_env != "rw" and sub != "status":
        raise KernelError("E_WORKSHOP_READONLY_MOUNT", f"伴游子命令 'companion {sub}' 会写入工程卷，禁止在 {mm_env} 只读挂载下执行", halt=True)

    raw_target = str(opts.get("target") or "").strip()
    if not raw_target and opts.get("scope"):
        raw_target = str(opts["scope"]).strip()
    allow_online = bool(opts.get("evolve")) or sub in ("start", "record", "status", "answer")
    target_domain, cli_alias = _validate_companion_target(runtime, engine_mod, raw_target, opts.get("alias"), allow_existing_online=allow_online)
    forge_scope = engine_mod._forge_scope_for_target(target_domain, opts.get("scope"), runtime=runtime, rehearsal=opts.get("rehearsal"))
    actor = str(opts.get("actor") or os.environ.get("GEWU_ACTOR") or "ForgeCompanion")

    if sub == "status" and mm_env != "rw":
        vbase, scope_root, _, _ = resolve_volume_and_scope(runtime.workspace_root, runtime.cfg, forge_scope, rehearsal=opts.get("rehearsal"), mount_mode="ro")
        comp_dir = scope_root / "S10-system/companion"
        _assert_companion_clean(comp_dir, engine_mod)
        sess, episodes, ans_map = _load_companion_state(comp_dir)
        eff_alias = str(opts.get("alias") or sess.get("cli_alias") or cli_alias)
        eff_title = str(opts.get("title") or sess.get("title") or f"{target_domain} 业务域")
        eff_pref = str(opts.get("scope_prefix") or sess.get("scope_prefix") or cli_alias[:4].upper() or "CASE")
        eff_idm = str(opts.get("id_mode") or sess.get("id_mode") or "compact_hash")
        bp = _infer_companion_blueprint(
            target_domain=target_domain, cli_alias=eff_alias, domain_title=eff_title,
            scope_prefix=eff_pref, id_mode=eff_idm, episodes=episodes, answers=ans_map, engine_mod=engine_mod,
        )
        return {
            "ok": True, "guard": "QA_GATE", "domain": "GewuForge", "scope": forge_scope, "action": "companion",
            "mount_mode": "ro",
            "data": {
                "subcommand": "status",
                "target_domain": target_domain,
                "cli_alias": eff_alias,
                "active_episode": sess.get("active_episode") or "",
                "episodes": [{"episode_id": e["episode_id"], "branch": e["branch"], "title": e["title"], "events_count": len(e["events"])} for e in episodes],
                "blueprint_preview": {
                    "domain_tier": bp["domain_tier"],
                    "uses_packs": bp["uses_packs"],
                    "objects": {k: {"prefix": v["prefix"], "role": v.get("role", "primary"), "required": v["required"], "optional": v["optional"]} for k, v in bp["objects"].items()},
                    "gates": [{"id": g["id"], "name": g["name"], "required_objects": g["required_objects"], "human_signoff_required": g.get("human_signoff_required", False)} for g in bp["gates"]],
                    "corrections_count": len(bp["corrections"]),
                },
                "questions": bp["questions"],
                "pending_questions_count": len(bp["pending_questions"]),
            },
            "capsule": {
                "tag": "[QA_GATE]",
                "summary": f"{target_domain} 伴游状态（只读）：已录 {len(episodes)} 集 / {bp['events_count']} 条事件，推断分档={bp['domain_tier']}，待决选择题={len(bp['pending_questions'])} 题",
                "orbit_next": [f"./gewu.command forge companion synthesize --target {target_domain}"],
            },
        }

    store, geng, scope_root = engine_mod._open_forge_volume(runtime, forge_scope, opts.get("rehearsal"))
    engine_mod._forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
        scope_root, forge_scope, target_domain=target_domain, cli_alias=cli_alias,
        target_kind="domain", project_status="exploring", actor=actor, rehearsal=opts.get("rehearsal"),
    )
    vbase = scope_root.parents[1]
    extra_roots = (runtime.workspace_root, vbase, Path.home())

    with engine_mod._workshop_lock(scope_root):
        engine_mod._assert_scope_single_target(store, scope_root, target_domain)
        comp_dir = scope_root / "S10-system/companion"
        _assert_companion_clean(comp_dir, engine_mod)
        sess, episodes, ans_map = _load_companion_state(comp_dir)

        eff_alias = str(opts.get("alias") or sess.get("cli_alias") or cli_alias).strip().lower()
        eff_title = engine_mod._clean_opt_text(opts.get("title") or sess.get("title") or f"{target_domain} 伴游业务域", 64) or f"{target_domain} 伴游业务域"
        raw_spref = str(opts.get("scope_prefix") or sess.get("scope_prefix") or re.sub(r"[^A-Z0-9]", "", eff_alias.upper())[:4] or "CASE").strip().upper()
        if not engine_mod._SCOPE_PREFIX_RE.fullmatch(raw_spref):
            raise KernelError("E_INVALID_SCOPE_PREFIX", f"非法作用域前缀 {raw_spref!r}")
        eff_idm = str(opts.get("id_mode") or sess.get("id_mode") or "compact_hash").strip()
        if eff_idm not in engine_mod._VALID_ID_MODES:
            raise KernelError("E_INVALID_ID_MODE", f"非法主键模式 {eff_idm!r}")

        if sub == "start":
            ep_order = [e["episode_id"] for e in episodes]
            if opts.get("episode"):
                ep_id = str(opts["episode"]).strip()
                if not _EPISODE_ID_RE.fullmatch(ep_id):
                    raise KernelError("E_INVALID_EPISODE_ID", f"伴游集编号 '{ep_id}' 非法（须匹配 ^EP-[A-Za-z0-9_-]{{1,24}}$，如 EP-01）")
            else:
                nums = [int(m.group(1)) for e in ep_order if (m := re.fullmatch(r"EP-(\d+)", e))]
                ep_id = f"EP-{(max(nums) if nums else 0) + 1:02d}"
            branch = _to_snake_ident(str(opts.get("branch") or "standard"), "standard")
            ep_title = engine_mod._clean_opt_text(opts.get("episode_title") or f"{eff_title} 实操带跑 ({ep_id})", 72)
            ep_dir = comp_dir / "episodes" / ep_id
            (ep_dir / "artifacts").mkdir(parents=True, exist_ok=True)
            now_s = utc_now_iso()
            ep_meta = {
                "episode_id": ep_id,
                "branch": branch,
                "title": ep_title,
                "created_at": (_read_json_obj(ep_dir / "meta.json").get("created_at") or now_s),
                "updated_at": now_s,
                "started_by": actor,
            }
            atomic_write_text(ep_dir / "meta.json", json.dumps(ep_meta, ensure_ascii=False, indent=2) + "\n")
            if ep_id not in ep_order:
                ep_order.append(ep_id)
            new_sess = {
                "schema": "gewu.forge-companion/1",
                "target_domain": target_domain,
                "cli_alias": eff_alias,
                "title": eff_title,
                "scope_prefix": raw_spref,
                "id_mode": eff_idm,
                "active_episode": ep_id,
                "episodes_order": ep_order,
                "created_at": str(sess.get("created_at") or now_s),
                "updated_at": now_s,
            }
            atomic_write_text(comp_dir / "session.json", json.dumps(new_sess, ensure_ascii=False, indent=2) + "\n")
            wb_id = f"wb-companion-{ep_id}"
            wb_dir = scope_root / "S10-system/tmp" / wb_id
            wb_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_text(wb_dir / "workbench.json", json.dumps({"id": wb_id, "title": f"{target_domain} 伴游草稿台 ({ep_id})", "created_at": now_s}, ensure_ascii=False, indent=2) + "\n")
            sess2, eps2, ans2 = _load_companion_state(comp_dir)
            bp2 = _infer_companion_blueprint(target_domain=target_domain, cli_alias=eff_alias, domain_title=eff_title, scope_prefix=raw_spref, id_mode=eff_idm, episodes=eps2, answers=ans2, engine_mod=engine_mod)
            tl_rel = _write_companion_timeline_html(scope_root, sess2, eps2, bp2)
            return {
                "ok": True, "guard": "DELIVERY_GATE", "domain": "GewuForge", "scope": forge_scope, "action": "companion",
                "data": {
                    "subcommand": "start",
                    "target_domain": target_domain,
                    "cli_alias": eff_alias,
                    "title": eff_title,
                    "episode_id": ep_id,
                    "branch": branch,
                    "workbench_id": wb_id,
                    "timeline_html": f"vol://GewuForge/{forge_scope}/{tl_rel}",
                },
                "capsule": {
                    "tag": "[DELIVERY_GATE]",
                    "summary": f"已开启 {target_domain} 伴游录制集 {ep_id}（分支={branch}，工作台={wb_id}）",
                    "orbit_next": [
                        f"./gewu.command forge companion record --target {target_domain} --kind input --modalities pdf --summary \"<输入原件说明>\"",
                        f"./gewu.command forge companion status --target {target_domain}",
                    ],
                },
            }

        if sub == "record":
            ep_id = str(opts.get("episode") or sess.get("active_episode") or "EP-01").strip()
            if not _EPISODE_ID_RE.fullmatch(ep_id):
                raise KernelError("E_INVALID_EPISODE_ID", f"非法伴游集编号 '{ep_id}'")
            ep_dir = comp_dir / "episodes" / ep_id
            (ep_dir / "artifacts").mkdir(parents=True, exist_ok=True)
            now_s = utc_now_iso()
            if not (ep_dir / "meta.json").is_file():
                atomic_write_text(ep_dir / "meta.json", json.dumps({"episode_id": ep_id, "branch": str(opts.get("branch") or "standard"), "title": f"{eff_title} ({ep_id})", "created_at": now_s, "updated_at": now_s}, ensure_ascii=False, indent=2) + "\n")

            raw_entries: List[Dict[str, Any]] = []
            if opts.get("batch"):
                b_arg = str(opts["batch"]).strip()
                if b_arg == "-":
                    b_txt = stdin_text
                else:
                    bp_f = assert_within_fence(runtime.workspace_root, (Path(b_arg) if Path(b_arg).is_absolute() else (runtime.workspace_root / b_arg)), allow_missing_leaf=False)
                    if bp_f.is_symlink():
                        raise KernelError("E_SYMLINK_REFUSED", "--batch 文件禁止符号链接", halt=True)
                    b_txt = bp_f.read_text("utf-8")
                try:
                    parsed_b = json.loads(b_txt)
                    if isinstance(parsed_b, list):
                        raw_entries.extend(x for x in parsed_b if isinstance(x, dict))
                    elif isinstance(parsed_b, dict):
                        raw_entries.append(parsed_b)
                except json.JSONDecodeError:
                    for ln in b_txt.splitlines():
                        if ln.strip():
                            raw_entries.append(json.loads(ln))
                if not raw_entries:
                    raise KernelError("E_EMPTY_BATCH", "companion record --batch 不能为空")
            else:
                raw_entries.append(dict(opts))

            recorded_out: List[Dict[str, Any]] = []
            for ent_in in raw_entries:
                kind = str(ent_in.get("kind") or "").strip().lower()
                if kind not in _VALID_KINDS:
                    raise KernelError("E_INVALID_EVENT_KIND", f"companion record 须指定合法 --kind（可选：{', '.join(sorted(_VALID_KINDS))}，当前：{kind!r}）")
                rec: Dict[str, Any] = {
                    "ts": utc_now_iso(),
                    "actor": actor,
                    "episode_id": ep_id,
                    "kind": kind,
                    "stage": _scrub_text(ent_in.get("stage") or "", extra_roots, 48).strip(),
                    "summary": _scrub_text(ent_in.get("summary") or ent_in.get("title") or "", extra_roots, 200).strip(),
                }
                if ent_in.get("object_hint"):
                    rec["object_hint"] = _to_snake_ident(str(ent_in["object_hint"]), "stage_item")
                if ent_in.get("fields"):
                    rec["fields"] = _sanitize_field_list(ent_in["fields"])
                raw_bkt = str(ent_in.get("bucket") or "").strip().lower()
                if raw_bkt:
                    if raw_bkt not in ("induction", "validation", "adversarial", "long_tail"):
                        raise KernelError("E_INVALID_EVAL_BUCKET", f"非法伴游样本分桶 '{raw_bkt}'（可选：induction | validation | adversarial | long_tail）")
                    rec["bucket"] = raw_bkt

                if kind == "input":
                    mods = [m.lower() for m in _split_csv(ent_in.get("modalities"))]
                    sf_arg = str(ent_in.get("source_file") or "").strip()
                    if sf_arg:
                        sf_p = Path(sf_arg) if Path(sf_arg).is_absolute() else (runtime.workspace_root / sf_arg)
                        sf_fenced = assert_within_fence(runtime.workspace_root, sf_p, allow_missing_leaf=False)
                        if sf_fenced.is_symlink() or not sf_fenced.is_file():
                            raise KernelError("E_INVALID_SOURCE_FILE", "--source-file 须为工作区围栏内普通文件")
                        ext = sf_fenced.suffix.lstrip(".").lower()
                        if ext and ext not in mods:
                            mods.append(ext)
                        rec["source_sha16"] = sha256_16(sf_fenced.read_bytes())
                        rec["source_ext"] = ext
                    rec["modalities"] = mods or ["brief"]
                elif kind == "checkpoint":
                    rec["signoff"] = bool(ent_in.get("signoff", True))
                    if ent_in.get("branch_key"):
                        rec["branch_key"] = _to_snake_ident(str(ent_in["branch_key"]), "standard")
                elif kind == "correction":
                    rk = str(ent_in.get("rule_kind") or "").strip().lower()
                    if rk and rk not in _VALID_RULE_KINDS:
                        raise KernelError("E_INVALID_RULE_KIND", f"非法 --rule-kind '{rk}'（可选：{', '.join(sorted(_VALID_RULE_KINDS))}）")
                    if rk:
                        rec["rule_kind"] = rk
                    if ent_in.get("must_contain"):
                        rec["must_contain"] = [_scrub_text(x, extra_roots, 64) for x in _split_csv(ent_in["must_contain"])]
                    if ent_in.get("forbid_words"):
                        rec["forbid_words"] = [_scrub_text(x, extra_roots, 32) for x in _split_csv(ent_in["forbid_words"])]
                    if ent_in.get("before"):
                        rec["before"] = _scrub_text(ent_in["before"], extra_roots, 96)
                    if ent_in.get("after"):
                        rec["after"] = _scrub_text(ent_in["after"], extra_roots, 96)
                elif kind == "artifact":
                    role_v = str(ent_in.get("role") or "primary").strip().lower()
                    if role_v not in _VALID_ROLES:
                        raise KernelError("E_INVALID_ARTIFACT_ROLE", f"非法交付物 --role '{role_v}'（可选：primary | package | constraint）")
                    art_raw = ""
                    bf_arg = str(ent_in.get("body_file") or ent_in.get("artifact_file") or "").strip()
                    if bf_arg == "-":
                        art_raw = stdin_text
                    elif bf_arg:
                        af_p = Path(bf_arg) if Path(bf_arg).is_absolute() else (runtime.workspace_root / bf_arg)
                        af_fenced = assert_within_fence(runtime.workspace_root, af_p, allow_missing_leaf=False)
                        if af_fenced.is_symlink() or not af_fenced.is_file():
                            raise KernelError("E_INVALID_ARTIFACT_FILE", "交付物文件须为工作区围栏内普通文件")
                        art_raw = af_fenced.read_text("utf-8", errors="replace")
                    elif ent_in.get("body"):
                        art_raw = str(ent_in["body"])
                    clean_art = _scrub_text(art_raw, extra_roots)
                    feats = _extract_artifact_features(clean_art)
                    art_sha = sha256_16((clean_art or rec["summary"]).encode("utf-8"))
                    art_fn = f"ART-{art_sha}.md"
                    if clean_art.strip():
                        atomic_write_text(ep_dir / "artifacts" / art_fn, clean_art.rstrip() + "\n")
                    rec.update({
                        "title": _scrub_text(ent_in.get("title") or rec["summary"] or "黄金交付样本", extra_roots, 72),
                        "role": role_v,
                        "accepted": bool(ent_in.get("accepted", True)),
                        "fm_fields": feats["fm_fields"],
                        "headings": feats["headings"],
                        "has_mermaid": feats["has_mermaid"],
                        "has_table": feats["has_table"],
                        "has_citations": feats["has_citations"],
                        "artifact_sha16": art_sha,
                        "artifact_rel": f"episodes/{ep_id}/artifacts/{art_fn}" if clean_art.strip() else "",
                        "body_preview": feats["body"][:600],
                    })
                elif kind == "capability_gap":
                    rec["tool_hint"] = _to_snake_ident(str(ent_in.get("tool_hint") or "domain_probe"), "domain_probe")
                    rec["io_mode"] = str(ent_in.get("io_mode") or "workbench_transform").strip()

                _append_jsonl(ep_dir / "events.jsonl", rec)
                recorded_out.append({"kind": kind, "episode_id": ep_id, "stage": rec.get("stage", ""), "object_hint": rec.get("object_hint", "")})

            ep_order = list(dict.fromkeys([*(sess.get("episodes_order") or []), ep_id]))
            new_sess = {
                "schema": "gewu.forge-companion/1",
                "target_domain": target_domain,
                "cli_alias": eff_alias,
                "title": eff_title,
                "scope_prefix": raw_spref,
                "id_mode": eff_idm,
                "active_episode": ep_id,
                "episodes_order": ep_order,
                "created_at": str(sess.get("created_at") or now_s),
                "updated_at": now_s,
            }
            atomic_write_text(comp_dir / "session.json", json.dumps(new_sess, ensure_ascii=False, indent=2) + "\n")
            sess2, eps2, ans2 = _load_companion_state(comp_dir)
            bp2 = _infer_companion_blueprint(target_domain=target_domain, cli_alias=eff_alias, domain_title=eff_title, scope_prefix=raw_spref, id_mode=eff_idm, episodes=eps2, answers=ans2, engine_mod=engine_mod)
            tl_rel = _write_companion_timeline_html(scope_root, sess2, eps2, bp2)
            return {
                "ok": True, "guard": "DELIVERY_GATE", "domain": "GewuForge", "scope": forge_scope, "action": "companion",
                "data": {
                    "subcommand": "record",
                    "target_domain": target_domain,
                    "episode_id": ep_id,
                    "recorded_count": len(recorded_out),
                    "recorded": recorded_out,
                    "total_events": bp2["events_count"],
                    "inferred_objects": list(bp2["object_order"]),
                    "inferred_uses_packs": bp2["uses_packs"],
                    "timeline_html": f"vol://GewuForge/{forge_scope}/{tl_rel}",
                },
                "capsule": {
                    "tag": "[DELIVERY_GATE]",
                    "summary": f"已向 {target_domain}/{ep_id} 记入 {len(recorded_out)} 条伴游信号（累计 {bp2['events_count']} 条，当前推断对象={','.join(bp2['object_order'])}）",
                    "orbit_next": [
                        f"./gewu.command forge companion status --target {target_domain}",
                        f"./gewu.command forge companion synthesize --target {target_domain}",
                    ],
                },
            }

        bp = _infer_companion_blueprint(
            target_domain=target_domain, cli_alias=eff_alias, domain_title=eff_title,
            scope_prefix=raw_spref, id_mode=eff_idm, episodes=episodes, answers=ans_map, engine_mod=engine_mod,
        )

        if sub == "status":
            if episodes:
                atomic_write_text(comp_dir / "questions.json", json.dumps({"target_domain": target_domain, "questions": bp["questions"]}, ensure_ascii=False, indent=2) + "\n")
                _write_companion_timeline_html(scope_root, sess, episodes, bp)
            return {
                "ok": True, "guard": "QA_GATE", "domain": "GewuForge", "scope": forge_scope, "action": "companion",
                "mount_mode": "rw",
                "data": {
                    "subcommand": "status",
                    "target_domain": target_domain,
                    "cli_alias": eff_alias,
                    "active_episode": sess.get("active_episode") or "",
                    "episodes": [{"episode_id": e["episode_id"], "branch": e["branch"], "title": e["title"], "events_count": len(e["events"])} for e in episodes],
                    "blueprint_preview": {
                        "domain_tier": bp["domain_tier"],
                        "uses_packs": bp["uses_packs"],
                        "objects": {k: {"prefix": v["prefix"], "role": v.get("role", "primary"), "required": v["required"], "optional": v["optional"]} for k, v in bp["objects"].items()},
                        "gates": [{"id": g["id"], "name": g["name"], "required_objects": g["required_objects"], "human_signoff_required": g.get("human_signoff_required", False)} for g in bp["gates"]],
                        "corrections_count": len(bp["corrections"]),
                    },
                    "questions": bp["questions"],
                    "pending_questions_count": len(bp["pending_questions"]),
                },
                "capsule": {
                    "tag": "[QA_GATE]",
                    "summary": f"{target_domain} 伴游状态：已录 {len(episodes)} 集 / {bp['events_count']} 条事件，推断分档={bp['domain_tier']}，待决选择题={len(bp['pending_questions'])} 题",
                    "orbit_next": (
                        [f"./gewu.command forge companion answer --target {target_domain} --question-id {bp['pending_questions'][0]['question_id']} --choice A"]
                        if bp["pending_questions"]
                        else [f"./gewu.command forge companion synthesize --target {target_domain}"]
                    ),
                },
            }

        if sub == "answer":
            qid = str(opts.get("question_id") or "").strip().upper()
            ch = str(opts.get("choice") or "").strip().upper()
            note = _scrub_text(opts.get("note") or "", extra_roots, 160).strip()
            q_hit = next((q for q in bp["questions"] if q["question_id"] == qid), None)
            if q_hit is None:
                valid_qs = ", ".join(q["question_id"] for q in bp["questions"]) or "当前无待决问题"
                raise KernelError("E_UNKNOWN_QUESTION_ID", f"未找到伴游消歧题 '{qid}'（当前可选：{valid_qs}）")
            if ch not in ("A", "B", "C", "D", "E"):
                raise KernelError("E_INVALID_CHOICE", f"伴游消歧选项须为 A..E 单选字母（当前：{ch!r}）")
            if ch == "E" and not note:
                raise KernelError("E_COMPANION_NOTE_REQUIRED", "选择 E（其他建议）时须通过 --note 填写非空具体说明")
            ans_ent = {
                "ts": utc_now_iso(),
                "question_id": qid,
                "category": q_hit["category"],
                "choice": ch,
                "note": note,
                "by": str(opts.get("by") or actor),
            }
            _append_jsonl(comp_dir / "answers.jsonl", ans_ent)
            sess2, eps2, ans2 = _load_companion_state(comp_dir)
            bp2 = _infer_companion_blueprint(target_domain=target_domain, cli_alias=eff_alias, domain_title=eff_title, scope_prefix=raw_spref, id_mode=eff_idm, episodes=eps2, answers=ans2, engine_mod=engine_mod)
            atomic_write_text(comp_dir / "questions.json", json.dumps({"target_domain": target_domain, "questions": bp2["questions"]}, ensure_ascii=False, indent=2) + "\n")
            _write_companion_timeline_html(scope_root, sess2, eps2, bp2)
            return {
                "ok": True, "guard": "DELIVERY_GATE", "domain": "GewuForge", "scope": forge_scope, "action": "companion",
                "data": {
                    "subcommand": "answer",
                    "target_domain": target_domain,
                    "answered": ans_ent,
                    "remaining_pending_count": len(bp2["pending_questions"]),
                    "pending_questions": bp2["pending_questions"],
                },
                "capsule": {
                    "tag": "[DELIVERY_GATE]",
                    "summary": f"已记录 {target_domain} 消歧题 {qid} 拍板选项 {ch}（剩余待决 {len(bp2['pending_questions'])} 题）",
                    "orbit_next": (
                        [f"./gewu.command forge companion answer --target {target_domain} --question-id {bp2['pending_questions'][0]['question_id']} --choice A"]
                        if bp2["pending_questions"]
                        else [f"./gewu.command forge companion synthesize --target {target_domain}"]
                    ),
                },
            }

        # sub == "synthesize"
        if bp["events_count"] == 0:
            raise KernelError(
                "E_COMPANION_EMPTY",
                f"{target_domain} 尚未录制任何伴游实操事件，请先执行 forge companion start 与 record",
                recovery=["forge", "companion", "start", "--target", target_domain],
            )
        if not opts.get("evolve"):
            _validate_companion_target(runtime, engine_mod, target_domain, eff_alias, allow_existing_online=False)

        atomic_write_text(comp_dir / "questions.json", json.dumps({"target_domain": target_domain, "questions": bp["questions"]}, ensure_ascii=False, indent=2) + "\n")
        _write_companion_timeline_html(scope_root, sess, episodes, bp)
        if opts.get("prepare_questions") or (bp["pending_questions"] and not opts.get("allow_pending") and not opts.get("evolve")):
            q0 = bp["pending_questions"][0] if bp["pending_questions"] else (bp["questions"][0] if bp["questions"] else None)
            return {
                "ok": bool(opts.get("prepare_questions")),
                "guard": "QA_GATE" if opts.get("prepare_questions") else "GUARD: INPUT_REQUIRED",
                **({"error_code": "E_COMPANION_DISAMBIGUATION_REQUIRED"} if not opts.get("prepare_questions") else {}),
                "domain": "GewuForge",
                "scope": forge_scope,
                "action": "companion",
                "data": {
                    "subcommand": "synthesize",
                    "status": "questions_pending",
                    "target_domain": target_domain,
                    "pending_questions": bp["pending_questions"],
                    "questions": bp["questions"],
                },
                "capsule": {
                    "tag": "[QA_GATE]" if opts.get("prepare_questions") else "[GUARD: INPUT_REQUIRED]",
                    "summary": f"{target_domain} 伴游凝结前有 {len(bp['pending_questions'])} 道 A..E 消歧单选题待拍板（亦可传 --allow-pending 直接采用 A 稳健默认策略）",
                    "orbit_next": (
                        [
                            f"./gewu.command forge companion answer --target {target_domain} --question-id {q0['question_id']} --choice A",
                            f"./gewu.command forge companion synthesize --target {target_domain} --allow-pending",
                        ]
                        if q0
                        else [f"./gewu.command forge companion synthesize --target {target_domain} --allow-pending"]
                    ),
                },
            }

        raw_tmode = str(opts.get("trial") or ("certify" if (opts.get("run_certify") or opts.get("run_trial")) else ("trial" if (opts.get("segment") or opts.get("paths") or opts.get("checkpoints")) else "none"))).strip().lower()
        trial_mode = {"full": "certify", "diagnose": "trial"}.get(raw_tmode, raw_tmode)
        if trial_mode not in ("none", "certify", "trial"):
            raise KernelError("E_INVALID_TRIAL_MODE", f"未知的 --trial 取值 '{raw_tmode}'（可选：none | trial | certify）")

        style_mod = engine_mod._style_module(runtime.domain_root)
        linter_mod = engine_mod._tool_linter_module(runtime.domain_root)
        substrate_dir = runtime.domain_root / "substrate"

        if opts.get("evolve"):
            synth_res = _evolve_existing_domain_in_lock(
                runtime=runtime, engine_mod=engine_mod, opts=opts, bp=bp, comp_dir=comp_dir,
                forge_scope=forge_scope, actor=actor, style_mod=style_mod, linter_mod=linter_mod,
                substrate_dir=substrate_dir, store=store, geng=geng, scope_root=scope_root,
            )
        else:
            synth_res = _synthesize_new_domain_in_lock(
                runtime=runtime, engine_mod=engine_mod, opts=opts, bp=bp, comp_dir=comp_dir,
                forge_scope=forge_scope, actor=actor, style_mod=style_mod, linter_mod=linter_mod,
                substrate_dir=substrate_dir, store=store, geng=geng, scope_root=scope_root,
            )

    sb_id = synth_res["sandbox_id"]
    trial_out: Optional[Dict[str, Any]] = None
    if trial_mode != "none":
        t_argv = ["--target", target_domain, "--scope", forge_scope, "--sandbox", sb_id, "--actor", actor]
        if opts.get("rehearsal"):
            t_argv.extend(["--rehearsal", str(opts["rehearsal"])])
        if trial_mode == "trial":
            for fk, fn in (("segment", "--segment"), ("paths", "--paths"), ("checkpoints", "--checkpoints")):
                if opts.get(fk):
                    t_argv.extend([fn, str(opts[fk])])
            trial_out = engine_mod.cmd_trial(runtime=runtime, argv=t_argv)
        else:
            trial_out = engine_mod.cmd_certify(runtime=runtime, argv=t_argv)

    ok_ret = True if trial_out is None else bool(trial_out.get("ok", True))
    nxt_cmds = (
        list((trial_out.get("capsule") or {}).get("orbit_next") or [])
        if trial_out is not None
        else [
            f"./gewu.command forge trial start --target {target_domain} --scope {forge_scope} --sandbox {sb_id}",
            f"./gewu.command forge certify --target {target_domain} --scope {forge_scope} --sandbox {sb_id}",
        ]
    )
    return {
        "ok": ok_ret,
        "guard": "DELIVERY_GATE",
        "domain": "GewuForge",
        "scope": forge_scope,
        "action": "companion",
        "data": {
            "subcommand": "synthesize",
            "target_domain": target_domain,
            "cli_alias": eff_alias,
            **synth_res,
            "sandbox_uri": f"vol://GewuForge/{forge_scope}/G03-sandbox/{sb_id}/domain_pkg",
            **({"trial_result": trial_out["data"]} if trial_out is not None else {}),
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"已由伴游轨迹凝结 {target_domain} 沙盘 G03-sandbox/{sb_id}/（模式={synth_res['mode']}，分档={synth_res['domain_tier']}，对象={len(synth_res['objects'])} 个，门禁={len(synth_res['gates'])} 道，联动试车={trial_mode}）",
            "orbit_next": nxt_cmds,
        },
    }


