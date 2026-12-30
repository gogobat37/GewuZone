"""Single-layer gate engine: Scale-1 hard rules & dicts.*, Scale-2 bounded RO hooks/*.py, Scale-3 IoC review & freeze."""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

from .codec import AttrDict, serialize_card_markdown, sha256_16
from .expr import ExprError, MAX_STAR_WALL_MS, eval_expr, eval_star_rule, gate_star_step_budget
from .graph import COLD_STATUSES, CausalGraph, package_member_fields, parse_citation_ref, select_attachment_tmpl
from . import store as _kstore
from .schema import topological_gate_order
from .store import (
    _read_json_obj, CardRecord, IDStore, KernelError, _atomic_write_card_with_case_rename, _dir_tree_sha16,
    _p_iso, _should_fsync, assert_within_fence, atomic_write_bytes, atomic_write_text, expand_attachment_path,
    is_link_or_junction, parse_sidecar_shas, scope_write_lock, utc_now_iso,
)

_DEFER_TAG_RE = re.compile(r"^\[D->([A-Za-z0-9_-]+)\]\s*(.+)$")
_PROV_TAG_RE = re.compile(r"^\[provisional(?::([^\]]*))?\]\s*(.*)$", re.I)
_CERT_HOOK_CACHE: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
_ID_NORM_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9_]{0,15}-(?:[0-9]{4,}|[0-9a-f]{6,12})\b")
MAX_HOOK_OUTPUT_BYTES = 1024 * 1024
_ALLOWED_REVIEW_KEYS = frozenset({"pack_digest", "reviewer", "reviewer_ref", "author", "review_mode", "verdicts", "notes"})
_VALID_VERDICTS = frozenset({"pass", "approved", "ok", "revise", "fail", "reject"})
# COLD_STATUSES = invalidated/dead states (trigger STALE); "archived" = settled historical archive (distinct in gate digest, excluded from COLD_STATUSES).
_NON_OK_STS = COLD_STATUSES | frozenset({"deferred", "revising", "returned", "rejected", "changes_requested", "deprecated", "archived", "cancelled", "paused"})
_PKG_EXCL_STS = COLD_STATUSES | frozenset({"rejected", "cancelled"})
_PRE_STS = frozenset({"draft", "open", "pending"})
_FP_SKIP_META = frozenset({
    "id", "uid", "object_type", "scope", "status", "body_sha256", "upstream_snapshots", "sidecar_shas",
    "frozen_by_package", "created_at", "updated_at", "updated_by", "review_round", "aliases",
})


def _canon_sha16(obj: Any) -> str:
    return sha256_16(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _rmode_label(rm: str) -> str:
    if rm == "self_checklist": return "降级清单自检（self_checklist）"
    if rm == "human_direct": return "人类直审（human_direct）"
    return "独立盲审（subagent_blind）"


def _frozen_owners(val: Any) -> List[str]:
    items = val if isinstance(val, (list, tuple)) else str(val or "").split(",")
    return list(dict.fromkeys(str(x).strip() for x in items if str(x).strip()))


def _dig_st(c: CardRecord, is_pkg: bool = False) -> str:
    if not c.meta.get("frozen_by_package") and (c.status in _NON_OK_STS or (not is_pkg and c.status in _PRE_STS)):
        return c.status
    return "@ok"


def _meta_sig(
    c: CardRecord,
    scoped_members: Optional[Set[str]] = None,
    skip_extra: Optional[Set[str]] = None,
    member_fields: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    mfs = member_fields if member_fields is not None else {"member_ids"}
    out: Dict[str, Any] = {}
    for k, v in sorted(c.meta.items()):
        if k in _FP_SKIP_META or (skip_extra and k in skip_extra) or v in (None, "", []): continue
        if k in mfs and isinstance(v, list) and scoped_members is not None:
            sv = [str(m) for m in v if str(m) in scoped_members]
            if sv:
                out[k] = sv
        else:
            out[k] = v
    return out


_HARD_GATE_INVARIANT_CODES = frozenset({"E_SYMLINK_REFUSED", "E_ROGUE_ROOT_ENTRY", "E_VERIFY_HOOK_MUTATED_VOLUME", "E_STATE_FILE_CORRUPT", "E_SIDECAR_TAMPERED", "E_BOUNDARY_ESCAPE", "E_CORRUPT_CARD_FILE"})
_PROV_HARD_RISK_RE = re.compile(r"(?:high|irreversible|critical|p0|高危|不可逆)", re.I)
_FAST_STAT_STAGING_THRESHOLD = 65536


def _clone_cards_shallow(cards: Mapping[str, CardRecord]) -> Dict[str, CardRecord]:
    """Snapshot CardRecord metadata/status before in-place mutations without re-scanning disk."""
    return {cid: c.clone() for cid, c in cards.items()}


@contextmanager
def _safe_temp_dir(prefix: str = "gw-", dir: Optional[str] = None) -> Iterator[str]:
    """Windows sandbox ACL-safe temp dir: cleanup errors never abort gate evaluation."""
    tdir = tempfile.mkdtemp(prefix=prefix, dir=dir)
    try:
        yield tdir
    finally:
        try:
            shutil.rmtree(tdir)
        except OSError:
            if not os.path.islink(tdir):
                try: os.chmod(tdir, 0o700)
                except OSError: pass
            try:
                for r_dir, dnames, fnames in os.walk(tdir, followlinks=False):
                    for nm, mode in (*((d, 0o700) for d in dnames), *((f, 0o600) for f in fnames)):
                        fp = os.path.join(r_dir, nm)
                        if not os.path.islink(fp):
                            try: os.chmod(fp, mode)
                            except OSError: pass
            except OSError: pass
            try: shutil.rmtree(tdir, ignore_errors=True)
            except OSError: pass


class GateEngine:
    """Declarative 3-scale gate engine: deterministic rules, RO snapshot hooks, IoC blind review & freeze."""

    def __init__(self, domain_root: Path, store: IDStore) -> None:
        self.domain_root = domain_root
        self.store = store
        self.cfg = store.cfg
        self.gates_list: List[Dict[str, Any]] = [g for g in (self.cfg.get("gates") or []) if isinstance(g, dict)]
        self.gates_by_id: Dict[str, Dict[str, Any]] = {str(g["id"]): g for g in self.gates_list}
        self.gate_order: List[str] = topological_gate_order(self.gates_list, [])
        self.gate_index: Dict[str, int] = {gid: i for i, gid in enumerate(self.gate_order)}
        pol = self.cfg.get("review_policy") or {}
        self.default_authority = str(pol.get("default_authority") or "interactive")
        self.enable_carried_pass = bool(pol.get("enable_carried_pass", True))
        self.max_rounds = int(pol.get("max_rounds_before_escalate") or 3)
        self.forbid_self_review = bool(pol.get("forbid_self_review", False))
        self.allow_self_review = (not self.forbid_self_review) and bool(pol.get("allow_degraded_self_review", True))
        self.require_verdict_note = bool(pol.get("require_verdict_note", False))
        self.require_reviewer_ref = bool(pol.get("require_reviewer_ref", False))
        self.autonomy_level = str(self.cfg.get("autonomy_level") or pol.get("autonomy_level") or "").strip()
        dep_targets = {str(d) for g in self.gates_list for d in (g.get("depends_on") or []) if str(d).strip()}
        sinks = {gid for gid in self.gate_order if gid not in dep_targets}
        self._sink_gates: Set[str] = sinks or ({self.gate_order[-1]} if self.gate_order else set())

    def _gate_enforcement(self, gate_id: str) -> str:
        gspec = self.gates_by_id.get(gate_id) or {}
        if gspec.get("freeze_on_signoff") or gspec.get("human_signoff_required"):
            return "enforce"
        exp = str(gspec.get("enforcement") or "").strip()
        if exp in ("enforce", "warn_only"):
            return exp
        if self.autonomy_level == "A1" and gate_id not in self._sink_gates:
            return "warn_only"
        return "enforce"

    def _finalize_gate_enforcement(self, gate_id: str, res: Dict[str, Any]) -> Dict[str, Any]:
        enf = self._gate_enforcement(gate_id)
        if res.get("passed"):
            return {**res, "soft_warned": bool(res.get("soft_warned", False)), "enforcement": enf, "gate_status": "WARN_PASS" if res.get("soft_warned") else "PASS"}
        if enf == "warn_only" and str(res.get("error_code") or "") not in _HARD_GATE_INVARIANT_CODES:
            wcode, wrsn = str(res.get("error_code") or "E_GATE_SOFT_WARN"), str(res.get("reason") or "")
            return {
                **res, "passed": True, "soft_warned": True, "enforcement": "warn_only", "gate_status": "WARN_PASS",
                "warning_code": wcode, "warning_reason": wrsn, "authority_mode": self._authority(gate_id)[0],
                "halt_required": False, "open_questions_deferred": int(res.get("open_questions_deferred") or 0),
                "error_code": "", "reason": f"[{self.autonomy_level or '软门禁'} 软门禁放行 · {wcode}] {wrsn}",
            }
        return {**res, "soft_warned": False, "enforcement": enf, "gate_status": "PENDING"}

    def _is_pkg(self, c: CardRecord) -> bool:
        return bool((self.store.objects.get(c.object_type) or {}).get("role") == "package")

    def _pkg_member_fields(self, c: Optional[CardRecord]) -> Tuple[str, ...]:
        if c is None: return ()
        return package_member_fields(self.store.objects.get(c.object_type))

    def _graph(self, cards: Dict[str, CardRecord]) -> CausalGraph:
        return CausalGraph(self.cfg, cards, purged_receipts=self.store.load_purged_receipts(), scope_root=self.store.scope_root)

    def _rubric_sha16(self, rrel: str) -> str:
        """Compute CRLF-normalized 16-hex SHA-256 of a rubric file for cross-platform consistency."""
        if not rrel: return ""
        rp = self.domain_root / rrel
        if not rp.is_file() or is_link_or_junction(rp): return ""
        return sha256_16(rp.read_bytes().replace(b"\r\n", b"\n"))

    @staticmethod
    def _build_token_map(cards: Mapping[str, CardRecord]) -> Dict[str, str]:
        tmap: Dict[str, str] = {cid: cid for cid in cards}
        for cid, c in sorted(cards.items()):
            tmap.setdefault(PurePosixPath(c.rel_path).stem, cid)
            if c.meta.get("uid"):
                tmap.setdefault(str(c.meta["uid"]), cid)
        for cid, c in sorted(cards.items()):
            for al in c.meta.get("aliases") or []:
                tmap.setdefault(str(al), cid)
        return tmap

    def _resolve_ref_id(
        self,
        raw: Any,
        cards: Mapping[str, CardRecord],
        *,
        graph: Optional[CausalGraph] = None,
        tmap: Optional[Mapping[str, str]] = None,
    ) -> str:
        tok = parse_citation_ref(raw)[0].strip()
        if not tok: return ""
        if graph is not None:
            resolved = graph.resolve_card_token(tok)
            if resolved: return resolved
        if tmap is not None and tok in tmap: return tmap[tok]
        if tok in cards: return tok
        m = re.match(r"^([A-Za-z][A-Za-z0-9_]{0,15}-(?:[0-9]{4,}|[0-9a-f]{6,12}))(?=$|[^0-9A-Za-z])", tok)
        if m and m.group(1) in cards: return m.group(1)
        return tok

    def _skip_sha_fields(self, c: CardRecord) -> Set[str]:
        sp_c = self.store.objects.get(c.object_type) or {}
        sc_ig = self.store.star_prog.constants.get("FINGERPRINT_IGNORE_FIELDS")
        d_ig = (sc_ig.get(c.object_type) if isinstance(sc_ig, Mapping) else None) or []
        ig = {str(x).strip() for x in [*(sp_c.get("fingerprint_ignore_fields") or []), *d_ig] if str(x).strip()}
        return ig | {
            str(sc["sha_field"]).strip()
            for sc in (sp_c.get("attachments") or {}).values()
            if isinstance(sc, Mapping) and sc.get("allow_on_frozen") and str(sc.get("sha_field") or "").strip()
        }

    def _sidecar_rel_meta(self, c: CardRecord) -> Dict[str, Dict[str, Any]]:
        sp_o = self.store.objects.get(c.object_type) or {}
        out: Dict[str, Dict[str, Any]] = {}
        for sname, scfg in sorted((sp_o.get("attachments") or {}).items()):
            if not isinstance(scfg, Mapping) or not scfg.get("path") or scfg.get("allow_on_frozen"): continue
            rel_s, _ = expand_attachment_path(
                self.store.scope_root,
                select_attachment_tmpl(scfg, c.meta, self.store.dicts),
                c.id,
                c.meta,
                card_rel=c.rel_path,
                partition_dir=str(sp_o.get("dir") or ""),
                status_bucket=self.store._status_bucket(sp_o, c.status),
                strict=False,
            )
            if rel_s:
                out[rel_s] = {"slot": str(sname), "kind": str(scfg.get("kind") or "file"), "hidden_from_export": bool(scfg.get("hidden_from_export"))}
        return out

    def _card_artifacts(self, c: CardRecord, *, strict: bool = False) -> Dict[str, str]:
        ck = getattr(c, "_cached_arts", None)
        if ck is not None and (not strict or ck[0]): return dict(ck[1])
        sp_o = self.store.objects.get(c.object_type) or {}
        tmpls = sp_o.get("artifact_paths") or []
        slots = sp_o.get("attachments") or {}
        if not tmpls and not slots: return {}
        out: Dict[str, str] = {}
        if tmpls and self.store.scope_root.is_dir():
            vmap: Dict[str, str] = {"id": c.id}
            for k, v in c.meta.items():
                if isinstance(v, str) and v.strip():
                    vs = v.strip().replace("\\", "/")
                    vmap[str(k)] = vs
                    pd = PurePosixPath(vs).parent.as_posix()
                    vmap[f"{k}_dir"] = "." if pd == "." else pd
            for raw_t in tmpls:
                s = str(raw_t or "").strip()
                if not s: continue
                miss = False

                def _rep(match: re.Match[str]) -> str:
                    nonlocal miss
                    val = vmap.get(match.group(1), "")
                    if not val:
                        miss = True
                    return val

                exp = re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", _rep, s).strip()
                if miss or not exp: continue
                while exp.startswith("./"):
                    exp = exp[2:]
                try:
                    tp = assert_within_fence(self.store.scope_root, self.store.scope_root / exp)
                except KernelError:
                    if strict:
                        raise
                    out[f"!invalid:{exp}"] = "escape"
                    continue
                if not tp.exists(): continue
                if tp.is_file():
                    out[tp.relative_to(self.store.scope_root).as_posix()] = sha256_16(tp.read_bytes())
                elif tp.is_dir():
                    for fp in sorted(tp.rglob("*")):
                        if any(p.startswith(".") for p in fp.relative_to(tp).parts): continue
                        if is_link_or_junction(fp):
                            if strict: raise KernelError("E_SYMLINK_REFUSED", f"受控数据卷内禁止符号链接：{fp.name}", halt=True)
                            out[f"!symlink:{fp.relative_to(self.store.scope_root).as_posix()}"] = "symlink"
                            continue
                        if fp.is_file():
                            out[fp.relative_to(self.store.scope_root).as_posix()] = sha256_16(fp.read_bytes())

        if isinstance(slots, Mapping) and slots:
            rec_shas = parse_sidecar_shas(c.meta.get("sidecar_shas"))
            pdir_s = str(sp_o.get("dir") or "")
            sbkt = self.store._status_bucket(sp_o, c.status)
            for sname, scfg in sorted(slots.items()):
                if not isinstance(scfg, Mapping) or not scfg.get("path") or scfg.get("verify_on_gate") is False: continue
                akind = str(scfg.get("kind") or "file").strip()
                allow_frz = bool(scfg.get("allow_on_frozen"))
                is_req = bool(scfg.get("required"))
                has_rec = str(sname) in rec_shas
                try:
                    rel_s, tp_s = expand_attachment_path(self.store.scope_root, select_attachment_tmpl(scfg, c.meta, self.store.dicts),
                        c.id, c.meta, card_rel=c.rel_path, partition_dir=pdir_s, status_bucket=sbkt, strict=(strict and (is_req or has_rec)))
                except KernelError:
                    if strict:
                        raise
                    out[f"!invalid:{sname}"] = "escape"
                    continue
                if akind == "file":
                    if not rel_s or tp_s is None or not tp_s.is_file():
                        if strict and is_req:
                            raise KernelError("E_SIDECAR_MISSING", f"卡片 {c.id} 缺少必填伴生槽位制品 '{sname}'", blame_ids=[c.id])
                        if strict and has_rec:
                            raise KernelError("E_SIDECAR_TAMPERED", f"卡片 {c.id} 已入账伴生制品 '{sname}' 在磁盘缺失", blame_ids=[c.id])
                        continue
                    dsha = sha256_16(tp_s.read_bytes())
                    if strict and has_rec and dsha != rec_shas[str(sname)]:
                        raise KernelError("E_SIDECAR_TAMPERED", f"卡片 {c.id} 伴生制品 '{sname}' 磁盘内容被私自篡改（{dsha} != {rec_shas[str(sname)]}）", blame_ids=[c.id])
                    if not allow_frz:
                        out[rel_s] = dsha
                else:
                    if not rel_s or tp_s is None or not tp_s.is_dir():
                        if strict and is_req:
                            raise KernelError("E_SIDECAR_MISSING", f"卡片 {c.id} 缺少必填目录伴生槽位 '{sname}'", blame_ids=[c.id])
                        if strict and has_rec:
                            raise KernelError("E_SIDECAR_TAMPERED", f"卡片 {c.id} 已入账目录伴生槽位 '{sname}' 在磁盘缺失", blame_ids=[c.id])
                        continue
                    dfiles: Dict[str, bytes] = {}
                    for fp in sorted(tp_s.rglob("*")):
                        r_sub = fp.relative_to(tp_s)
                        if any(p.startswith(".") for p in r_sub.parts): continue
                        if is_link_or_junction(fp):
                            if strict:
                                raise KernelError("E_SYMLINK_REFUSED", f"伴生目录 '{sname}' 内禁止符号链接：{fp.name}", halt=True)
                            out[f"!symlink:{rel_s}/{r_sub.as_posix()}"] = "symlink"
                            continue
                        if fp.is_file():
                            dfiles[r_sub.as_posix()] = fp.read_bytes()
                    if strict and is_req and not dfiles:
                        raise KernelError("E_SIDECAR_MISSING", f"卡片 {c.id} 必填目录伴生槽位 '{sname}' 为空", blame_ids=[c.id])
                    dsha = _dir_tree_sha16(dfiles)
                    if strict and has_rec and dsha != rec_shas[str(sname)]:
                        raise KernelError("E_SIDECAR_TAMPERED", f"卡片 {c.id} 目录伴生槽位 '{sname}' 磁盘内容被私自篡改（{dsha} != {rec_shas[str(sname)]}）", blame_ids=[c.id])
                    if not allow_frz:
                        for sub_r, fb in sorted(dfiles.items()):
                            out[f"{rel_s}/{sub_r}"] = sha256_16(fb)
        res_arts = dict(sorted(out.items()))
        object.__setattr__(c, "_cached_arts", (bool(strict or (ck and ck[0])), res_arts))
        return dict(res_arts)

    def _card_fp(self, c: CardRecord) -> str:
        ip = self._is_pkg(c)
        arts = self._card_artifacts(c)
        return _canon_sha16(
            {
                "st": _dig_st(c, ip),
                "body": c.body_sha256,
                "snaps": sorted(str(x) for x in (c.meta.get("upstream_snapshots") or [])),
                "meta": _meta_sig(c, skip_extra=self._skip_sha_fields(c)),
                **({"artifacts": arts} if arts else {}),
            }
        )

    def _review_rules(self, gspec: Dict[str, Any]) -> Tuple[bool, bool, bool, str]:
        rm = str(gspec.get("review_mode") or ("subagent_blind" if self.forbid_self_review else "")).strip()
        ns = bool(self.forbid_self_review or not self.allow_self_review or gspec.get("forbid_self_review", rm == "subagent_blind"))
        return (ns, bool(gspec.get("require_verdict_note", self.require_verdict_note)),
            bool(gspec.get("require_reviewer_ref", self.require_reviewer_ref)), rm)

    def _sp(self, name: str) -> Path:
        return self.store.scope_root / self.store.system_dir_name / f"state/{name}"

    def _load_state_dict(self, name: str, default: Dict[str, Any]) -> Dict[str, Any]:
        p = self._sp(name)
        if is_link_or_junction(p): raise KernelError("E_SYMLINK_REFUSED", f"状态文件禁止符号链接：{name}", halt=True)
        if not p.exists(): return default
        try:
            d = json.loads(p.read_text("utf-8-sig"))
            if isinstance(d, dict): return d
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise KernelError("E_STATE_FILE_CORRUPT", f"门禁状态文件损坏（state/{name}）：{exc}", halt=True) from exc
        raise KernelError("E_STATE_FILE_CORRUPT", f"门禁状态文件结构非法（state/{name}）", halt=True)

    def load_gates_state(self) -> Dict[str, Any]:
        return self._load_state_dict("gates.json", {"records": {}})

    def _save_gates_state(self, st: Dict[str, Any]) -> None:
        atomic_write_text(self._sp("gates.json"), json.dumps(st, ensure_ascii=False, indent=2) + "\n")

    def load_mandate(self) -> Dict[str, Any]:
        return self._load_state_dict("mandate.json", {"mode": self.default_authority, "until_gate": "", "by": "", "note": ""})

    def set_mandate(self, until_gate: str, *, by: str, note: str) -> Dict[str, Any]:
        self.store.assert_writable()
        self.store.ensure_scope_dirs()
        if until_gate and until_gate != "interactive" and until_gate not in self.gates_by_id:
            raise KernelError("E_UNKNOWN_GATE", f"未知授权终点门禁 '{until_gate}'（可选：{', '.join(self.gate_order)}）")
        if not until_gate or until_gate == "interactive":
            pl = {"mode": "interactive", "until_gate": "", "by": by, "note": note, "updated_at": utc_now_iso()}
        else:
            pl = {"mode": "mandate", "mandate_id": f"M-{_canon_sha16([self.store.scope_id, until_gate, by, note])[:8]}",
                "until_gate": until_gate, "by": by, "note": note, "updated_at": utc_now_iso()}
        atomic_write_text(self._sp("mandate.json"), json.dumps(pl, ensure_ascii=False, indent=2) + "\n")
        return pl

    def _authority(self, gate_id: str) -> Tuple[str, bool]:
        m = self.load_mandate()
        ug = str(m.get("until_gate") or "")
        if m.get("mode") != "mandate" or ug not in self.gate_index or gate_id not in self.gate_index:
            return "interactive", True
        return "mandate", not (self.gate_index[gate_id] < self.gate_index[ug])

    def _rkey(self, gid: str, pkg_id: Optional[str]) -> str:
        return f"{gid}::{pkg_id}" if pkg_id else gid

    def _eff_pfps(
        self, gspec: Dict[str, Any], gstate: Dict[str, Any], pkg_id: Optional[str], rec: Dict[str, Any], *, rubric_sha: str = ""
    ) -> Dict[str, str]:
        out: Dict[str, str] = {}
        recs = gstate.get("records") or {}
        gid_s = str(gspec.get("id") or "")
        if rec.get("review_status") != "RESET" and not rec.get("ignore_inherit_pass"):
            for ug in gspec.get("inherit_pass_from") or []:
                ug_s = str(ug)
                ugs = self.gates_by_id.get(ug_s) or {}
                ursha = self._rubric_sha16(str(ugs.get("rubric") or ""))
                for r_k, urec in sorted(recs.items()):
                    if (r_k == ug_s or r_k.startswith(f"{ug_s}::")) and isinstance(urec, dict) and urec.get("review_status") == "PASS":
                        lr_u = str(urec.get("last_rubric_sha") or "")
                        if not ursha or not lr_u or lr_u == ursha:
                            out.update({str(k): str(v) for k, v in (urec.get("passed_card_fingerprints") or {}).items() if str(k) != (pkg_id or "")})
            if gid_s:
                for r_k, srec in sorted(recs.items()):
                    if (r_k == gid_s or r_k.startswith(f"{gid_s}::")) and isinstance(srec, dict) and srec.get("review_status") == "PASS":
                        lr_s = str(srec.get("last_rubric_sha") or "")
                        if not rubric_sha or not lr_s or lr_s == rubric_sha:
                            out.update({str(k): str(v) for k, v in (srec.get("passed_card_fingerprints") or {}).items()})
        last_rsha = str(rec.get("last_rubric_sha") or "")
        if not rubric_sha or not last_rsha or last_rsha == rubric_sha:
            out.update(rec.get("passed_card_fingerprints") or {})
        return out

    def _resolve_pkg(self, gspec: Dict[str, Any], cards: Dict[str, CardRecord], pkg_id: Optional[str]) -> Optional[CardRecord]:
        if str(gspec.get("gate_scope") or "instance") != "package": return None
        ptypes = {ot for ot, sp in self.store.objects.items() if sp.get("role") == "package"}
        pcards = sorted([c for c in cards.values() if c.object_type in ptypes and c.status not in COLD_STATUSES], key=lambda x: x.id)
        if pkg_id:
            raw = str(pkg_id).strip()
            c = cards.get(raw) or cards.get(self._resolve_ref_id(raw, cards))
            if c and (not ptypes or c.object_type in ptypes): return c
            prj = c if (c and c.object_type == "project" and c.status not in COLD_STATUSES) else next((x for x in sorted(cards.values(), key=lambda z: z.id) if x.object_type == "project" and x.status not in COLD_STATUSES and str(x.meta.get("project_id") or "").strip() == raw), None)
            if prj is not None or any(str(x.meta.get("project_id") or "").strip() == raw for x in pcards):
                pv = str(prj.meta.get("project_id") or "").strip() if prj is not None else raw
                pp = [x for x in pcards if pv and str(x.meta.get("project_id") or "").strip() == pv]
                if len(pp) == 1: return pp[0]
                if not pp: raise KernelError("E_PACKAGE_REQUIRED", f"课题 '{pv}' 尚无交付包对象（门禁 {gspec['id']}）")
                raise KernelError("E_PACKAGE_AMBIGUOUS", f"课题 '{pv}' 含 {len(pp)} 个交付包（{', '.join(x.id for x in pp[:5])}），门禁 {gspec['id']} 请通过 --package <包ID> 指定")
            raise KernelError("E_PACKAGE_NOT_FOUND", f"未找到有效的交付包 '{pkg_id}'")
        if len(pcards) == 1: return pcards[0]
        if not pcards: raise KernelError("E_PACKAGE_REQUIRED", f"门禁 {gspec['id']} 为 package 级门禁，尚无交付包对象")
        raise KernelError("E_PACKAGE_AMBIGUOUS", f"门禁 {gspec['id']} 请通过 --package 指定批次包")

    def _eval_ctx(self, cards: Dict[str, CardRecord], pkg_card: Optional[CardRecord], *, graph: Optional[CausalGraph] = None) -> Dict[str, Any]:
        ctx: Dict[str, Any] = {"cards": AttrDict({ot: [c.to_eval_proxy() for _, c in sorted(cards.items()) if c.object_type == ot and c.status not in COLD_STATUSES] for ot in self.store.objects}),
            "dicts": self.store.dicts}
        if pkg_card is not None:
            tmap = None if graph is not None else self._build_token_map(cards)
            pp = pkg_card.to_eval_proxy()
            mfields = self._pkg_member_fields(pkg_card) or ("member_ids",)
            ids_by_f: Dict[str, List[str]] = {}
            ordered_ids: List[str] = []
            seen_ids: Set[str] = set()
            for mf in mfields:
                f_ids: List[str] = []
                for raw_m in pkg_card.meta.get(mf) or []:
                    t = self._resolve_ref_id(raw_m, cards, graph=graph, tmap=tmap)
                    if t in cards and cards[t].status not in _PKG_EXCL_STS and t not in f_ids:
                        f_ids.append(t)
                        if t not in seen_ids:
                            seen_ids.add(t)
                            ordered_ids.append(t)
                ids_by_f[mf] = f_ids
            ext = [
                c.id
                for c in cards.values()
                if c.id != pkg_card.id
                and c.status not in _PKG_EXCL_STS
                and any(self._resolve_ref_id(u, cards, graph=graph, tmap=tmap) == pkg_card.id for u in (c.meta.get("upstream_ids") or []))
                and c.id not in seen_ids
            ]
            for eid in ext:
                seen_ids.add(eid)
                ordered_ids.append(eid)
            all_m = [cards[mid] for mid in ordered_ids]
            all_px = [c.to_eval_proxy() for c in all_m]
            by_type: Dict[str, List[Any]] = {ot: [] for ot in self.store.objects}
            for c, px in zip(all_m, all_px):
                by_type.setdefault(c.object_type, []).append(px)
            by_field = AttrDict({mf: [cards[mid].to_eval_proxy() for mid in ids_by_f[mf]] for mf in mfields})
            primary_ids = list(dict.fromkeys([*(ids_by_f.get(mfields[0]) or ()), *ext]))
            pp.update(
                {
                    "by_type": AttrDict(by_type),
                    "by_field": by_field,
                    "members": [cards[mid].to_eval_proxy() for mid in primary_ids],
                    "all_members": all_px,
                }
            )
            ctx["pkg"] = pp
        return ctx

    def _walk_scope_files(self, *, skip_rel_dirs: Set[str], skip_exact: Set[str] = frozenset(), include_links: bool = False, include_dotfiles: bool = False, include_dirs: bool = False) -> Iterator[Tuple[str, Path, bool]]:
        sroot = self.store.scope_root
        if not sroot.is_dir():
            return
        skip_names = frozenset({".git", ".obsidian", "_shadows", "_rehearsals", "__pycache__"})
        for cur_root, dirnames, filenames in os.walk(sroot, topdown=True, followlinks=False):
            cpath = Path(cur_root)
            rel_dir = "" if cpath == sroot else cpath.relative_to(sroot).as_posix()
            kept_dirs: List[str] = []
            for dn in sorted(dirnames):
                if dn in skip_names or (dn.startswith(".") and not include_dotfiles):
                    continue
                drel = f"{rel_dir}/{dn}" if rel_dir else dn
                if drel in skip_rel_dirs:
                    continue
                dp = cpath / dn
                if is_link_or_junction(dp):
                    if include_links:
                        yield drel, dp, True
                    continue
                if include_dirs:
                    yield f"!dir:{drel}", dp, False
                kept_dirs.append(dn)
            dirnames[:] = kept_dirs
            for fn in sorted(filenames):
                if fn == ".DS_Store" or fn.endswith(".lock") or (fn.startswith(".") and not include_dotfiles):
                    continue
                frel = f"{rel_dir}/{fn}" if rel_dir else fn
                if frel in skip_exact:
                    continue
                fp = cpath / fn
                if is_link_or_junction(fp):
                    if include_links:
                        yield frel, fp, True
                    continue
                if fp.is_file():
                    yield frel, fp, False

    def _fast_vol_mutation_fp(self) -> str:
        """Hybrid anti-tamper fingerprint: SHA-256 on cards/state/logs/dotfiles, 5-tuple stat on heavy assets, plus dir topology."""
        sdir = self.store.system_dir_name
        heavy_px = tuple([f"{sdir}/assets/", *(f"{sdir}/{ig.strip('/')}/" for ig in self.store.snapshot_ignore_dirs if ig.strip("/") and ig.strip("/") != "tmp")])
        stg_px = tuple(f"{zk.strip('/')}/" for zk, zv in self.store.staging_zones.items() if not zv.get("path_glob") and zk.strip("/"))
        stg_globs = tuple(str(zv.get("path_glob") or "").strip("/") for zv in self.store.staging_zones.values() if zv.get("path_glob"))
        digests: Dict[str, str] = {}
        for rpos, p, is_lnk in self._walk_scope_files(skip_rel_dirs={f"{sdir}/tmp"}, include_links=True, include_dotfiles=True, include_dirs=True):
            if rpos.startswith("!dir:"):
                digests[rpos] = "dir"
                continue
            try:
                st = p.lstat()
            except OSError:
                continue
            if is_lnk:
                try:
                    ltarget = os.readlink(p)
                except OSError:
                    ltarget = "?"
                digests[rpos] = f"lnk:{st.st_ino}:{st.st_mtime_ns}:{ltarget}"
            elif rpos.startswith(heavy_px) or (st.st_size > _FAST_STAT_STAGING_THRESHOLD and ((stg_px and rpos.startswith(stg_px)) or "/20-assets/" in f"/{rpos}" or any(PurePosixPath(rpos).match(f"{gp}/*") or PurePosixPath(rpos).match(f"{gp}/**/*") for gp in stg_globs))):
                digests[rpos] = f"stat:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}:{st.st_mode}"
            else:
                digests[rpos] = f"sha:{st.st_mode & 0o777:o}:{sha256_16(p.read_bytes())}"
        sbase = self.store.scope_root / sdir / "tmp/.shadow-baseline.json"
        if sbase.is_file() and not is_link_or_junction(sbase):
            try:
                digests[f"{sdir}/tmp/.shadow-baseline.json"] = f"sha:{sha256_16(sbase.read_bytes())}"
            except OSError:
                pass
        return _canon_sha16(digests)

    def _hook_content_fp(self) -> str:
        """Content+mode digest of hook-visible scope files (excluding transient gate/review/log state) for certify reuse."""
        sdir = self.store.system_dir_name
        skip_d = {f"{sdir}/tmp", f"{sdir}/logs", f"{sdir}/state/reviews"}
        digs = {rpos: f"{p.stat().st_mode & 0o111:o}:{sha256_16(p.read_bytes())}" for rpos, p,
            _ in self._walk_scope_files(skip_rel_dirs=skip_d, skip_exact={f"{sdir}/state/gates.json"})}
        return _canon_sha16(digs)

    def _target_cards(
        self,
        gspec: Dict[str, Any],
        cards: Dict[str, CardRecord],
        pkg_card: Optional[CardRecord],
        req_types: List[str],
        *,
        graph: Optional[CausalGraph] = None,
    ) -> List[CardRecord]:
        tt = {str(x) for x in (gspec.get("target_types") or []) if str(x).strip()}
        if pkg_card is not None:
            tmap = None if graph is not None else self._build_token_map(cards)
            ms = {pkg_card.id,
                *(self._resolve_ref_id(m, cards, graph=graph, tmap=tmap) for mf in self._pkg_member_fields(pkg_card) for m in (pkg_card.meta.get(mf) or []))}
            for c in cards.values():
                if any(self._resolve_ref_id(u, cards, graph=graph, tmap=tmap) == pkg_card.id for u in (c.meta.get("upstream_ids") or [])):
                    ms.add(c.id)
            res = [
                cards[cid]
                for cid in sorted(ms)
                if cid in cards and cards[cid].status not in COLD_STATUSES and (not tt or cards[cid].object_type in tt)
            ]
            return res or ([pkg_card] if pkg_card.status not in COLD_STATUSES else [])
        ts = tt or (set(req_types) | {str(ot) for ot in (gspec.get("status_in") or {}).keys()})
        return [cards[cid] for cid in sorted(cards) if cards[cid].status not in COLD_STATUSES and (not ts or cards[cid].object_type in ts)]

    def _expand_upstream_closure(self, seeds: Set[str], cards: Dict[str, CardRecord], graph: CausalGraph) -> Set[str]:
        closure: Set[str] = set()
        queue = [cid for cid in seeds if cid in cards]
        while queue:
            cur = queue.pop()
            if cur in closure or cur not in cards: continue
            closure.add(cur)
            for up in graph.upstream_edges.get(cur) or ():
                if up in cards and up not in closure:
                    queue.append(up)
        return closure

    def _pkg_closure_ids(self, pkg_card: CardRecord, cards: Dict[str, CardRecord], graph: CausalGraph) -> Set[str]:
        seeds = {pkg_card.id,
            *(self._resolve_ref_id(m, cards, graph=graph) for mf in self._pkg_member_fields(pkg_card) for m in (pkg_card.meta.get(mf) or []))}
        for c in cards.values():
            if any(self._resolve_ref_id(u, cards, graph=graph) == pkg_card.id for u in (c.meta.get("upstream_ids") or [])):
                seeds.add(c.id)
        return self._expand_upstream_closure(seeds, cards, graph)

    def _resolve_closure_target(
        self, cards: Dict[str, CardRecord], graph: CausalGraph, raw_pkg_id: Optional[str]
    ) -> Tuple[Optional[str], Optional[CardRecord], Optional[Set[str]]]:
        raw = str(raw_pkg_id or "").strip()
        if not raw: return None, None, None
        c = cards.get(raw) or cards.get(self._resolve_ref_id(raw, cards, graph=graph))
        if c is None or c.status in COLD_STATUSES:
            c = next((x for x in sorted(cards.values(), key=lambda z: z.id) if x.object_type == "project" and x.status not in COLD_STATUSES and str(x.meta.get("project_id") or "").strip() == raw), None)
        if c is None or c.status in COLD_STATUSES:
            p_seeds = {x.id for x in cards.values() if x.status not in COLD_STATUSES and str(x.meta.get("project_id") or "").strip() == raw}
            if p_seeds: return raw, None, self._expand_upstream_closure(p_seeds, cards, graph)
            raise KernelError("E_PACKAGE_NOT_FOUND", f"未找到有效的交付包或课题对象 '{raw}'")
        if self._is_pkg(c): return c.id, c, self._pkg_closure_ids(c, cards, graph)
        if c.object_type == "project":
            pv = str(c.meta.get("project_id") or "").strip()
            seeds = {x.id for x in cards.values() if x.id == c.id or (pv and str(x.meta.get("project_id") or "").strip() == pv)}
            return c.id, None, self._expand_upstream_closure(seeds, cards, graph)
        raise KernelError("E_PACKAGE_NOT_FOUND", f"对象 '{raw}' 非交付包（role=package）或课题清单（project）")

    def _check_closure_gate(
        self,
        gate_id: str,
        sc_cards: Dict[str, CardRecord],
        sc_graph: CausalGraph,
        gstate: Dict[str, Any],
        *,
        run_hooks: bool = False,
        _visited: Optional[Set[str]] = None,
    ) -> Dict[str, Any]:
        s1 = self.evaluate_stage1(gate_id, sc_cards, sc_graph, package_id=None,
            run_hooks=run_hooks, _visited=_visited, _memo=None, _closure_mode=True)
        if not s1["ok"]:
            return self._finalize_gate_enforcement(gate_id, {"passed": False, "reason": s1["failed_rule"], "error_code": s1["error_code"], "blame_ids": s1.get("blame_ids") or []})
        gspec = self.gates_by_id[gate_id]
        rec = (gstate.get("records") or {}).get(gate_id) or {}
        tcs = s1["target_cards"]
        if s1["rubric"]:
            rsha = self._rubric_sha16(s1["rubric"])
            pfps = self._eff_pfps(gspec, gstate, None, rec, rubric_sha=rsha)
            unrev = [tc.id for tc in tcs if pfps.get(tc.id) != self._card_fp(tc)]
            if not tcs or unrev or rec.get("review_status") == "RESET":
                return self._finalize_gate_enforcement(gate_id, {"passed": False, "reason": f"门禁 {gate_id} 包关联上游卡片尚未完成审阅或已变动", "error_code": "E_REVIEW_REQUIRED", "blame_ids": unrev})
        if gspec.get("human_signoff_required"):
            recs_all = gstate.get("records") or {}
            sfps: Dict[str, str] = {}
            any_sig = False
            for rk_s, rv_s in recs_all.items():
                if not isinstance(rv_s, Mapping) or rv_s.get("human_signoff") is not True:
                    continue
                if rk_s == gate_id or str(rk_s).startswith(f"{gate_id}::"):
                    any_sig = True
                    sfps.update(dict(rv_s.get("signed_card_fingerprints") or rv_s.get("passed_card_fingerprints") or {}))
            unsig = [tc.id for tc in tcs if sfps.get(tc.id) != self._card_fp(tc)]
            if not any_sig or unsig:
                return self._finalize_gate_enforcement(gate_id, {"passed": False, "reason": f"门禁 {gate_id} 包关联上游卡片尚未完成人类签批或签批后已变动", "error_code": "E_HUMAN_SIGNOFF_REQUIRED", "blame_ids": unsig})
        return self._finalize_gate_enforcement(gate_id, {
            "passed": True, "stage1_passed": True, "stage2_reviewed": True, "human_signed_off": True,
            "review_mode": str(rec.get("last_review_mode") or ""),
            "reason": f"{gate_id}（{gspec.get('name', gate_id)}）包关联因果闭包已通过验收",
        })

    def _pack_digest(self, gid: str, pkg_id: Optional[str], rrel: str, tcards: Sequence[CardRecord]) -> str:
        rsha = self._rubric_sha16(rrel)
        has_tt = bool((self.gates_by_id.get(gid) or {}).get("target_types"))
        tids = {c.id for c in tcards} if has_tt else None
        citems = []
        for c in sorted(tcards, key=lambda x: x.id):
            arts = self._card_artifacts(c)
            citems.append(
                {
                    "id": c.id,
                    "status": _dig_st(c, self._is_pkg(c)),
                    "body_sha256": c.body_sha256,
                    "upstream_snapshots": sorted(str(x) for x in (c.meta.get("upstream_snapshots") or [])),
                    "meta": _meta_sig(
                        c,
                        tids if self._is_pkg(c) else None,
                        skip_extra=self._skip_sha_fields(c),
                        member_fields=set(self._pkg_member_fields(c)) or {"member_ids"},
                    ),
                    **({"artifacts": arts} if arts else {}),
                }
            )
        return _canon_sha16({"gate": gid, "package": pkg_id or "", "rubric_sha": rsha, "cards": citems})

    def evaluate_stage1(
        self,
        gate_id: str,
        cards: Dict[str, CardRecord],
        graph: CausalGraph,
        *,
        package_id: Optional[str] = None,
        run_hooks: bool = True,
        _visited: Optional[Set[str]] = None,
        _memo: Optional[Dict[str, Any]] = None,
        _closure_mode: bool = False,
    ) -> Dict[str, Any]:
        if gate_id not in self.gates_by_id: raise KernelError("E_UNKNOWN_GATE", f"未知的门禁编号 '{gate_id}'")
        gspec = self.gates_by_id[gate_id]
        is_pkg_gate = str(gspec.get("gate_scope") or "instance") == "package"
        full_cards, full_graph = cards, graph
        if is_pkg_gate:
            pkg_card = self._resolve_pkg(gspec, cards, package_id)
            eff_pkg = pkg_card.id if pkg_card else None
        elif package_id and not _closure_mode:
            eff_pkg, _, cids_sc = self._resolve_closure_target(cards, graph, package_id)
            pkg_card = None
            cards = {cid: cards[cid] for cid in (cids_sc or ()) if cid in cards}
            graph = self._graph(cards)
        else:
            pkg_card, eff_pkg = None, None
        if _memo is None or not _memo.get("__root_ok__"):
            try:
                self.store.check_strict_root_clean()
            except KernelError as exc:
                return {"ok": False, "error_code": exc.code, "failed_rule": exc.message, "blame_ids": [], "package_id": eff_pkg}
            if _memo is not None:
                _memo["__root_ok__"] = True

        gstate = _memo["__gstate__"] if (_memo is not None and "__gstate__" in _memo) else self.load_gates_state()
        ctx = self._eval_ctx(cards, pkg_card, graph=graph)
        vis = {*(_visited or set()), gate_id}

        for dep in (str(d) for d in (gspec.get("depends_on") or []) if str(d) not in (_visited or set())):
            dep_is_pkg = str(self.gates_by_id[dep].get("gate_scope") or "instance") == "package"
            if _closure_mode and not dep_is_pkg:
                ds = self._check_closure_gate(dep, cards, graph, gstate, run_hooks=run_hooks, _visited=vis)
            else:
                dep_pkg = eff_pkg if (dep_is_pkg or (not is_pkg_gate and eff_pkg)) else None
                ds = self.check_gate_full(dep, full_cards, full_graph, package_id=dep_pkg, run_hooks=run_hooks, _visited=vis, _memo=_memo)
                if not ds["passed"] and eff_pkg and pkg_card is not None and not dep_is_pkg:
                    cids = self._pkg_closure_ids(pkg_card, full_cards, full_graph)
                    sc_c = {cid: full_cards[cid] for cid in cids if cid in full_cards}
                    ds_c = self._check_closure_gate(dep, sc_c, self._graph(sc_c), gstate, run_hooks=run_hooks, _visited=vis)
                    if ds_c["passed"]:
                        ds = ds_c
            if not ds["passed"]:
                return {"ok": False, "error_code": "E_PREDECESSOR_GATE_UNPASSED",
                    "failed_rule": f"前置门禁 {dep} 未通过（{ds['reason']}）", "blame_ids": ds.get("blame_ids") or [], "package_id": eff_pkg}

        req_objs = [str(x) for x in (gspec.get("required_objects") or [])]
        rubric = str(gspec.get("rubric") or "")
        hooks_cfg = list(gspec.get("hooks") or [])
        cond_asserts: List[Dict[str, Any]] = []
        for cond in gspec.get("conditional_checks") or []:
            try:
                cond_ok = eval_expr(str(cond["when"]), ctx, auto_blame=False).passed
            except ExprError as exc:
                return {"ok": False, "error_code": exc.code, "failed_rule": f"门禁条件表达式异常：{exc.message}",
                    "blame_ids": [pkg_card.id] if pkg_card else [], "package_id": eff_pkg}
            if cond_ok:
                req_objs.extend(str(x) for x in (cond.get("required_objects") or []))
                if cond.get("rubric"):
                    rubric = str(cond["rubric"])
                hooks_cfg.extend(cond.get("hooks") or [])
                cond_asserts.extend(cond.get("asserts") or [])

        pkg_sids = ({pkg_card.id, *(m["id"] for m in ctx["pkg"]["all_members"])} if pkg_card is not None else None)
        pkg_mfs = self._pkg_member_fields(pkg_card)
        pkg_req = set((self.store.objects.get(pkg_card.object_type) or {}).get("required_fields") or ()) if pkg_card is not None else set()
        if (
            pkg_card is not None
            and (any(pkg_card.meta.get(mf) for mf in pkg_mfs) or bool(set(pkg_mfs) & pkg_req))
            and not ctx["pkg"]["all_members"]
        ):
            return {"ok": False, "error_code": "E_EMPTY_ACTIVE_PACKAGE",
                "failed_rule": f"交付包 {pkg_card.id} 关联成员均已处于冷态，无有效活跃内容", "blame_ids": [pkg_card.id], "package_id": eff_pkg}

        for rot in req_objs:
            if pkg_card:
                pres = [m for m in [pkg_card.to_eval_proxy(), *ctx["pkg"]["all_members"]] if m["object_type"] == rot]
            else:
                pres = [c for c in cards.values() if c.object_type == rot and c.status not in COLD_STATUSES]
            if not pres:
                return {"ok": False, "error_code": "E_REQUIRED_OBJECT_MISSING", "failed_rule": f"门禁 {gate_id} 缺少有效 '{rot}' 卡片",
                    "blame_ids": [pkg_card.id] if pkg_card else [], "package_id": eff_pkg}

        tcards = self._target_cards(gspec, cards, pkg_card, req_objs, graph=graph)
        chk_cards = ([pkg_card, *tcards] if (pkg_card is not None and all(c.id != pkg_card.id for c in tcards)) else list(tcards))
        for c in chk_cards:
            try:
                self._card_artifacts(c, strict=True)
            except KernelError as exc:
                if exc.code in _HARD_GATE_INVARIANT_CODES:
                    return {"ok": False, "error_code": exc.code, "failed_rule": exc.message, "blame_ids": exc.blame_ids or [c.id], "package_id": eff_pkg}

        for ot, alist in (gspec.get("status_in") or {}).items():
            aset = {str(s) for s in alist}
            check_cold = bool(aset & COLD_STATUSES)
            vio = [
                c.id
                for c in sorted(cards.values(), key=lambda x: x.id)
                if (pkg_sids is None or c.id in pkg_sids)
                and c.object_type == ot
                and (check_cold or c.status not in COLD_STATUSES)
                and c.status not in aset
            ]
            if vio:
                return {"ok": False, "error_code": "E_STATUS_NOT_CONVERGED",
                    "failed_rule": f"门禁 {gate_id} 要求 '{ot}' 状态收敛于 {sorted(aset)}", "blame_ids": vio, "package_id": eff_pkg}

        for cb in gspec.get("covered_by") or []:
            uncov, _, _ = graph.check_covered_by(str(cb["every"]), str(cb["by"]), scoped_ids=pkg_sids)
            if uncov:
                return {"ok": False, "error_code": "E_COVERAGE_GAP",
                    "failed_rule": f"覆盖率未达标：'{cb['every']}' 未被 '{cb['by']}' 覆盖", "blame_ids": uncov, "package_id": eff_pkg}

        if gspec.get("enforce_upstream_freshness"):
            smap = (
                _memo["__stale_inst__"]
                if (_memo is not None and pkg_card is None and eff_pkg is None and "__stale_inst__" in _memo)
                else graph.all_stale_cards(package_card=pkg_card)
            )
            if smap:
                fid = next(iter(smap))
                return {"ok": False, "error_code": "E_STALE_UPSTREAM", "failed_rule": f"存在待复核卡片 {fid}（{smap[fid][0]}）",
                    "blame_ids": sorted(smap.keys()), "stale_details": smap, "package_id": eff_pkg}

        qpol = str(gspec.get("question_policy") or "H")
        qcards = ([cards[cid] for cid in sorted(self._pkg_closure_ids(pkg_card, cards, graph)) if cid in cards and cards[cid].status not in COLD_STATUSES] if pkg_card is not None else [c for c in cards.values() if c.status not in COLD_STATUSES]) if qpol == "H" else tcards
        blk_ids, blk_s, def_c, cidx = [], [], 0, self.gate_index.get(gate_id, 0)
        for c in sorted(qcards, key=lambda x: x.id):
            for qs in (str(q).strip() for q in (c.meta.get("open_questions") or []) if str(q).strip()):
                dm, pm = _DEFER_TAG_RE.match(qs), _PROV_TAG_RE.match(qs)
                prov_ok = bool(pm and pm.group(2).strip() and not _PROV_HARD_RISK_RE.search(pm.group(1) or ""))
                if qpol != "H" and ((dm and self.gate_index.get(dm.group(1), -1) > cidx) or prov_ok):
                    def_c += 1
                    continue
                if c.id not in blk_ids:
                    blk_ids.append(c.id)
                blk_s.append(f"{c.id}: {qs}")
        if blk_ids:
            return {"ok": False, "error_code": "E_OPEN_QUESTIONS_BLOCKED",
                "failed_rule": f"门禁 {gate_id} 存在未决必清疑问（{blk_s[0]}）", "blame_ids": blk_ids, "package_id": eff_pkg}

        if _memo is not None and "__tmap__" in _memo:
            tmap_g, aux_md = _memo["__tmap__"], _memo["__aux__"]
        else:
            tmap_g = self._build_token_map(full_cards)
            aux_md = self.store.aux_markdown_stems()
            if _memo is not None:
                _memo["__tmap__"] = tmap_g
                _memo["__aux__"] = aux_md

        for c in chk_cards:
            try:
                self.store.verify_card_hygiene(c, full_cards, tmap_g, aux_md)
                self._card_artifacts(c, strict=True)
            except KernelError as exc:
                return {"ok": False, "error_code": exc.code, "failed_rule": exc.message, "blame_ids": exc.blame_ids or [c.id], "package_id": eff_pkg}
            spc = self.store.objects.get(c.object_type) or {}
            if c.status not in [str(s) for s in (spc.get("statuses") or ["active"])]:
                return {"ok": False, "error_code": "E_INVALID_STATUS",
                    "failed_rule": f"卡片 {c.id} 状态 '{c.status}' 非法", "blame_ids": [c.id], "package_id": eff_pkg}
            for ef, avs in (spc.get("enums") or {}).items():
                if ef in c.meta and c.meta[ef] != "" and str(c.meta[ef]) not in [str(v) for v in avs]:
                    return {"ok": False, "error_code": "E_INVALID_ENUM",
                        "failed_rule": f"卡片 {c.id} 字段 '{ef}' 枚举值非法", "blame_ids": [c.id], "package_id": eff_pkg}
            cp = c.to_eval_proxy()
            try:
                inv_fail = self.store.check_card_invariants(cp, c.object_type, c.id)
            except ExprError as exc:
                return {"ok": False, "error_code": exc.code, "failed_rule": f"卡片不变量异常：{exc.message}", "blame_ids": [c.id], "package_id": eff_pkg}
            if inv_fail is not None:
                return {"ok": False, "error_code": "E_CARD_INVARIANT_FAILED", "failed_rule": inv_fail[0], "blame_ids": inv_fail[1], "package_id": eff_pkg}

        fb_g_blames = [pkg_card.id] if pkg_card else ([eff_pkg] if (eff_pkg and eff_pkg in full_cards) else [])
        g_budget = gate_star_step_budget(sum(len(v) for v in ctx["cards"].values()))
        seen_star_g: Set[str] = set()
        for asrt in [*(gspec.get("asserts") or []), *cond_asserts]:
            if asrt.get("rule"):
                seen_star_g.add(str(asrt["rule"]).strip())
            try:
                a_ok, a_msg, a_blm = self.store.eval_rule_item(asrt, ctx, auto_blame=True, default_blame=fb_g_blames, max_steps=g_budget, max_wall_ms=MAX_STAR_WALL_MS)
            except ExprError as exc:
                return {"ok": False, "error_code": exc.code, "failed_rule": f"门禁断言异常：{exc.message}", "blame_ids": fb_g_blames, "package_id": eff_pkg}
            if not a_ok:
                return {"ok": False, "error_code": "E_GATE_ASSERT_FAILED", "failed_rule": a_msg, "blame_ids": a_blm or fb_g_blames, "package_id": eff_pkg}

        for sfn_g in [fn for fn in self.store.star_prog.functions if fn.lower() == f"gate_{gate_id.lower()}" and fn not in seen_star_g]:
            try:
                sr_g = eval_star_rule(self.store.star_prog, sfn_g, ctx, default_blame=fb_g_blames, max_steps=g_budget, max_wall_ms=MAX_STAR_WALL_MS)
            except ExprError as exc:
                return {"ok": False, "error_code": exc.code, "failed_rule": f"门禁断言异常：{exc.message}", "blame_ids": fb_g_blames, "package_id": eff_pkg}
            if not sr_g.passed:
                return {"ok": False, "error_code": "E_GATE_ASSERT_FAILED", "failed_rule": sr_g.message, "blame_ids": sr_g.blame_ids or fb_g_blames, "package_id": eff_pkg}

        if run_hooks and hooks_cfg:
            hcache = _memo.setdefault("__hooks__", {}) if _memo is not None else None
            use_cert_hcache = (
                os.environ.get("GEWU_CERTIFY_FAST_HOOK_CACHE") == "1"
                and not _should_fsync(self.store.scope_root / self.store.system_dir_name)
            )
            hc_fp = ""
            if use_cert_hcache:
                hc_fp = (_memo.get("__hc_fp__") if _memo is not None else None) or self._hook_content_fp()
                if _memo is not None: _memo["__hc_fp__"] = hc_fp
            pfp: Optional[str] = None
            pre_resolved: Dict[str, Tuple[Optional[Tuple[str, str, str, str]], Optional[Dict[str, Any]]]] = {}
            for hk in hooks_cfg:
                rh = str(hk.get("script") if isinstance(hk, dict) else hk).strip()
                hkey = (rh, eff_pkg or "")
                if hcache is not None and hkey in hcache:
                    pre_resolved[rh] = (None, hcache[hkey])
                    continue
                if use_cert_hcache:
                    hp_c = (self.domain_root / rh).resolve()
                    if hp_c.is_file() and not is_link_or_junction(self.domain_root / rh):
                        ck_h = (str(hp_c), sha256_16(hp_c.read_bytes()), eff_pkg or "", hc_fp)
                        if ck_h in _CERT_HOOK_CACHE:
                            pre_resolved[rh] = (ck_h, dict(_CERT_HOOK_CACHE[ck_h]))
                            continue
                        pre_resolved[rh] = (ck_h, None)
                        continue
                pre_resolved[rh] = (None, None)
            need_uncached = any(v[1] is None for v in pre_resolved.values())
            direct_ro = need_uncached and self.store.scope_root.is_dir() and not is_link_or_junction(self.store.scope_root)
            pending_cache: List[Tuple[Tuple[str, str], Optional[Tuple[str, str, str, str]], Dict[str, Any]]] = []
            with (nullcontext(self.store.scope_root) if direct_ro else (self._prepare_ro_snapshot() if need_uncached else nullcontext(None))) as shared_snap:
                if need_uncached:
                    pfp = self._fast_vol_mutation_fp()
                for hk in hooks_cfg:
                    rh = str(hk.get("script") if isinstance(hk, dict) else hk).strip()
                    tsec = max(5, min(int((hk.get("timeout_sec") if isinstance(hk, dict) else 0) or 30), 120))
                    hkey = (rh, eff_pkg or "")
                    ck_h, cached_hr = pre_resolved.get(rh, (None, None))
                    if cached_hr is not None:
                        hr = cached_hr
                    else:
                        hr = self._run_ro_hook(rh, tsec, eff_pkg, prebuilt_snap=shared_snap)
                        if pfp is not None and pfp != self._fast_vol_mutation_fp():
                            raise KernelError("E_VERIFY_HOOK_MUTATED_VOLUME", f"只读探针 '{rh}' 违规改动了主数据卷或门禁状态", halt=True)
                        pending_cache.append((hkey, ck_h, hr))
                    if hr.get("passed") is not True:
                        fls = hr.get("failures") or ["只读探针未通过"]
                        return {"ok": False, "error_code": hr.get("error_code") or "E_VERIFY_HOOK_FAILED", "failed_rule": f"{rh} 未通过：{fls[0]}",
                            "blame_ids": hr.get("blame_ids") or ([pkg_card.id] if pkg_card else []), "verify_failures": fls, "package_id": eff_pkg}
                for hkey, ck_h, hr in pending_cache:
                    if hcache is not None:
                        hcache[hkey] = hr
                    if ck_h is not None and hr.get("passed") is True:
                        if len(_CERT_HOOK_CACHE) >= 128:
                            _CERT_HOOK_CACHE.pop(next(iter(_CERT_HOOK_CACHE)))
                        _CERT_HOOK_CACHE[ck_h] = dict(hr)

        pdig = self._pack_digest(gate_id, eff_pkg, rubric, tcards)
        return {
            "ok": True,
            "gate_id": gate_id,
            "package_id": eff_pkg,
            "rubric": rubric,
            "target_cards": tcards,
            "open_questions_deferred": def_c,
            "pack_digest": pdig,
            "gates_state": gstate,
            "state_record": (gstate.get("records") or {}).get(self._rkey(gate_id, eff_pkg)) or {},
        }

    @contextmanager
    def _prepare_ro_snapshot(
        self,
        *,
        staged_overrides: Optional[Tuple[Dict[str, CardRecord], Dict[str, CardRecord], Sequence[str]]] = None,
        staged_files: Optional[Mapping[str, bytes]] = None,
        staged_dirs: Optional[Mapping[str, Mapping[str, bytes]]] = None,
    ) -> Iterator[Path]:
        with _safe_temp_dir(prefix="gw-ro-snap-") as sdir_tmp:
            snap = Path(sdir_tmp) / "scope"
            if self.store.scope_root.is_dir():
                sr_root = self.store.scope_root
                sdir_root = self.store.scope_root / self.store.system_dir_name
                ign_set = {d.strip("/") for d in self.store.snapshot_ignore_dirs if d.strip("/")}
                has_stg_assets = any("/20-assets/" in f"/{k.strip('/')}/" for k in (*(staged_files or ()), *(staged_dirs or ())))

                def _ignore_heavy(src: str, names: List[str]) -> Set[str]:
                    sp = Path(src)
                    ign = {n for n in names if n in (".kernel.lock", ".DS_Store") or n.endswith(".lock") or (n == "20-assets" and not has_stg_assets)}
                    if sp == sr_root: return ign | {n for n in names if n in (".git", ".obsidian")}
                    if sp == sdir_root or sdir_root in sp.parents:
                        rel_pre = "" if sp == sdir_root else (sp.relative_to(sdir_root).as_posix() + "/")
                        return ign | {n for n in names if f"{rel_pre}{n}" in ign_set}
                    return ign

                shutil.copytree(self.store.scope_root, snap, symlinks=True, ignore=_ignore_heavy)
                for sp_i in sorted(snap.rglob("*"), reverse=True):
                    if is_link_or_junction(sp_i):
                        try:
                            os.rmdir(sp_i) if (os.name == "nt" and sp_i.is_dir()) else sp_i.unlink()
                        except OSError:
                            pass
            else:
                snap.mkdir(parents=True, exist_ok=True)

            if staged_overrides is not None:
                old_cs, stg_cs, touch_ids = staged_overrides
                for sid in touch_ids:
                    sc = stg_cs.get(sid)
                    if sc is None: continue
                    oc = old_cs.get(sid)
                    if oc and oc.rel_path != sc.rel_path:
                        if (snap / oc.rel_path).is_file():
                            try:
                                (snap / oc.rel_path).unlink()
                            except OSError:
                                pass
                        sp_o = self.store.objects.get(sc.object_type) or {}
                        act_t_o = str(sp_o.get("path_template") or "")
                        old_par_s = PurePosixPath(oc.rel_path).parent
                        new_par_s = PurePosixPath(sc.rel_path).parent
                        if (
                            "{id}" in PurePosixPath(act_t_o).parent.name
                            and old_par_s != new_par_s
                            and (old_par_s.name == sid or old_par_s.name.startswith(f"{sid}-"))
                            and (snap / old_par_s.as_posix()).is_dir()
                        ):
                            src_sd = assert_within_fence(snap, snap / old_par_s.as_posix())
                            dst_sd = assert_within_fence(snap, snap / new_par_s.as_posix())
                            for s_cf in sorted(src_sd.rglob("*")):
                                if s_cf.is_file() and not is_link_or_junction(s_cf):
                                    r_cf = s_cf.relative_to(src_sd).as_posix()
                                    atomic_write_bytes(assert_within_fence(dst_sd, dst_sd / r_cf), s_cf.read_bytes())
                            shutil.rmtree(src_sd, ignore_errors=True)
                    ro_o = self.store._field_order(sc.object_type)
                    atomic_write_text(assert_within_fence(snap, snap / sc.rel_path),
                        serialize_card_markdown(sc.meta, sc.body, auto_footer=sc.auto_footer, extra_field_order=ro_o))
            if staged_files:
                for srel, sbytes in staged_files.items():
                    atomic_write_bytes(assert_within_fence(snap, snap / srel), sbytes)
            if staged_dirs:
                for drel, dfiles in staged_dirs.items():
                    sdst = assert_within_fence(snap, snap / drel)
                    if sdst.exists() and not sdst.is_dir():
                        try:
                            sdst.unlink()
                        except OSError:
                            pass
                    keep_rels = {PurePosixPath(k).as_posix() for k in dfiles.keys()}
                    if sdst.is_dir():
                        for ex_p in sorted(sdst.rglob("*"), reverse=True):
                            if ex_p.is_file() and ex_p.relative_to(sdst).as_posix() not in keep_rels:
                                try:
                                    ex_p.unlink()
                                except OSError:
                                    pass
                    sdst.mkdir(parents=True, exist_ok=True)
                    for f_rel, f_bytes in dfiles.items():
                        atomic_write_bytes(assert_within_fence(sdst, sdst / f_rel), f_bytes)

            chl: List[Path] = []
            for p in [*sorted(snap.rglob("*"), reverse=True), snap]:
                try:
                    p.chmod(stat.S_IMODE(p.stat().st_mode) & ~0o222)
                    chl.append(p)
                except OSError:
                    pass
            try:
                yield snap
            finally:
                for p in reversed(chl):
                    try:
                        p.chmod(0o755 if p.is_dir() else 0o644)
                    except OSError:
                        pass

    def _run_ro_hook(
        self,
        rel_hook: str,
        timeout_sec: int,
        pkg_id: Optional[str],
        *,
        staged_overrides: Optional[Tuple[Dict[str, CardRecord], Dict[str, CardRecord], Sequence[str]]] = None,
        staged_files: Optional[Mapping[str, bytes]] = None,
        staged_dirs: Optional[Mapping[str, Mapping[str, bytes]]] = None,
        prebuilt_snap: Optional[Path] = None,
    ) -> Dict[str, Any]:
        hp = (self.domain_root / rel_hook).resolve()
        dr = self.domain_root.resolve()
        if dr not in hp.parents or not hp.is_file() or is_link_or_junction(self.domain_root / rel_hook):
            return {"passed": False, "error_code": "E_VERIFY_HOOK_MISSING", "failures": [f"门禁只读探针不存在或越界：{rel_hook}"]}

        def _kill_proc_tree(p: Any) -> None:
            try:
                if os.name != "nt":
                    os.killpg(p.pid, signal.SIGKILL)
                else:
                    try:
                        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                    p.kill()
            except OSError:
                try:
                    p.kill()
                except OSError:
                    pass

        snap_ctx = (
            nullcontext(prebuilt_snap)
            if (prebuilt_snap is not None and staged_overrides is None and not staged_files and not staged_dirs)
            else self._prepare_ro_snapshot(staged_overrides=staged_overrides, staged_files=staged_files, staged_dirs=staged_dirs)
        )
        with snap_ctx as snap, _safe_temp_dir(prefix="gw-ro-hook-") as tdir:
            env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "LANG", "LC_ALL") if k in os.environ}
            env.update(
                {
                    "HOME": tdir,
                    "USERPROFILE": tdir,
                    "TMPDIR": tdir,
                    "TEMP": tdir,
                    "TMP": tdir,
                    "PYTHONNOUSERSITE": "1",
                    "PYTHONDONTWRITEBYTECODE": "1",
                }
            )
            popen_kw: Dict[str, Any] = {"start_new_session": (os.name != "nt")}
            if os.name == "nt":
                popen_kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            try:
                proc = subprocess.Popen([sys.executable, "-I", "-X", "utf8", "-B", str(hp), "--snapshot-root", str(snap), "--package", pkg_id or ""],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=tdir, env=env, **popen_kw)
                oc_buf: List[bytes] = []
                ec_buf: List[bytes] = []
                ov = {"f": False}

                def _dr(pipe: Any, dst: List[bytes]) -> None:
                    tot = 0
                    while True:
                        try:
                            b = pipe.read(32768)
                        except (OSError, ValueError):
                            break
                        if not b: break
                        tot += len(b)
                        if tot <= MAX_HOOK_OUTPUT_BYTES:
                            dst.append(b)
                        else:
                            ov["f"] = True

                t1 = threading.Thread(target=_dr, args=(proc.stdout, oc_buf), daemon=True)
                t2 = threading.Thread(target=_dr, args=(proc.stderr, ec_buf), daemon=True)
                t1.start()
                t2.start()
                try:
                    proc.wait(timeout=timeout_sec)
                except subprocess.TimeoutExpired:
                    _kill_proc_tree(proc)
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
                    return {"passed": False, "failures": [f"只读探针超时（>{timeout_sec}s）"]}
                t1.join(2)
                t2.join(2)
                if t1.is_alive() or t2.is_alive():
                    _kill_proc_tree(proc)
                    for _pp in (proc.stdout, proc.stderr):
                        try:
                            if _pp is not None:
                                _pp.close()
                        except OSError:
                            pass
                    return {"passed": False, "failures": ["只读探针退出后输出管道未关闭（疑似派生残留子进程）"]}
                if ov["f"]: return {"passed": False, "failures": ["只读探针输出超过 1 MiB"]}
                so = b"".join(oc_buf).decode("utf-8", "replace").strip()
                se = b"".join(ec_buf).decode("utf-8", "replace").strip()
                if proc.returncode != 0:
                    try:
                        ph_err = json.loads(so) if so else {}
                        if isinstance(ph_err, dict) and ph_err.get("failures"): return {**ph_err, "passed": False}
                    except json.JSONDecodeError:
                        pass
                    return {"passed": False, "failures": [se or f"探针返回非零退出码 {proc.returncode}"]}
                ph = json.loads(so) if so else {"passed": False, "failures": [se or "探针无输出"]}
                return dict(ph) if isinstance(ph, dict) else {"passed": False, "failures": ["探针输出须为 JSON 对象"]}
            except (OSError, json.JSONDecodeError) as exc:
                return {"passed": False, "failures": [f"探针输出解析失败：{exc}"]}

    def check_gate_full(
        self,
        gate_id: str,
        cards: Dict[str, CardRecord],
        graph: CausalGraph,
        *,
        package_id: Optional[str] = None,
        run_hooks: bool = True,
        _visited: Optional[Set[str]] = None,
        _memo: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if _memo is None: _memo = {}
        mkey = f"chk:{gate_id}:{package_id or '*'}:{int(run_hooks)}"
        if mkey in _memo: return _memo[mkey]
        s1 = self.evaluate_stage1(gate_id, cards, graph, package_id=package_id, run_hooks=run_hooks, _visited=_visited, _memo=_memo)
        if not s1["ok"]:
            res: Dict[str, Any] = {
                "passed": False,
                "stage1_passed": False,
                "stage2_reviewed": False,
                "human_signed_off": False,
                "reason": s1["failed_rule"],
                "error_code": s1["error_code"],
                "blame_ids": s1.get("blame_ids") or [],
                "package_id": s1.get("package_id"),
                "stage1": s1,
            }
        else:
            gspec = self.gates_by_id[gate_id]
            rec = s1["state_record"]
            dig = s1["pack_digest"]
            rok = (not s1["rubric"]) or (rec.get("review_status") == "PASS" and rec.get("reviewed_pack_digest") == dig)
            sok = (not gspec.get("human_signoff_required")) or (rec.get("human_signoff") is True and rec.get("signoff_pack_digest") == dig)
            rm_rec = str(rec.get("last_review_mode") or "subagent_blind") if (rok and s1["rubric"]) else ""
            ns_g = self._review_rules(gspec)[0]
            if not rok:
                w_msg = (
                    f"门禁 {gate_id} 硬规则已通过，待执行 review-pack 与独立盲审 record-review（subagent_blind）"
                    if ns_g
                    else f"门禁 {gate_id} 硬规则已通过，待执行 review-pack 与门禁审阅 record-review（优先 subagent_blind，无子代理宿主可降级 self_checklist）"
                )
                res = {
                    "passed": False,
                    "stage1_passed": True,
                    "stage2_reviewed": False,
                    "human_signed_off": sok,
                    "review_mode": "",
                    "pack_digest": dig,
                    "package_id": s1["package_id"],
                    "open_questions_deferred": s1["open_questions_deferred"],
                    "reason": w_msg,
                    "error_code": "E_REVIEW_REQUIRED",
                    "blame_ids": [],
                }
            elif not sok:
                if rm_rec == "self_checklist":
                    s2_msg = f"门禁 {gate_id} 降级清单自检已通过（self_checklist，非独立盲审），待人类签批 human-signoff"
                elif rm_rec == "human_direct":
                    s2_msg = f"门禁 {gate_id} 人类直审已通过（human_direct），待人类签批 human-signoff"
                else:
                    s2_msg = f"门禁 {gate_id} 盲审已通过（subagent_blind），待人类签批 human-signoff"
                res = {
                    "passed": False,
                    "stage1_passed": True,
                    "stage2_reviewed": True,
                    "human_signed_off": False,
                    "review_mode": rm_rec,
                    "pack_digest": dig,
                    "package_id": s1["package_id"],
                    "open_questions_deferred": s1["open_questions_deferred"],
                    "reason": s2_msg,
                    "error_code": "E_HUMAN_SIGNOFF_REQUIRED",
                    "blame_ids": [],
                }
            else:
                am, hr = self._authority(gate_id)
                ok_msg = f"{gate_id}（{gspec.get('name', gate_id)}）已通过全部验收" + (f"［{_rmode_label(rm_rec)}］" if rm_rec else "")
                res = {
                    "passed": True,
                    "stage1_passed": True,
                    "stage2_reviewed": True,
                    "human_signed_off": True,
                    "review_mode": rm_rec,
                    "pack_digest": dig,
                    "package_id": s1["package_id"],
                    "open_questions_deferred": s1["open_questions_deferred"],
                    "authority_mode": am,
                    "halt_required": hr,
                    "reason": ok_msg,
                }
        res = self._finalize_gate_enforcement(gate_id, res)
        if _memo is not None:
            _memo[mkey] = res
        return res

    def export_review_pack(self, gate_id: str, *, package_id: Optional[str] = None, focused: bool = False, shards: int = 0) -> Dict[str, Any]:
        is_rw = self.store.mount_mode != "ro"
        if is_rw:
            self.store.ensure_scope_dirs()
        lock_ctx = scope_write_lock(self.store.scope_root, self.store.system_dir_name) if is_rw else nullcontext()
        with lock_ctx:
            cards = self.store.scan_cards()
            self.store._last_ro_cards = cards
            s1 = self.evaluate_stage1(gate_id, cards, self._graph(cards), package_id=package_id, run_hooks=True, _memo={})
            if not s1["ok"]:
                raise KernelError(s1["error_code"], s1["failed_rule"], blame_ids=s1.get("blame_ids") or [])
            gspec = self.gates_by_id[gate_id]
            rrel = s1["rubric"]
            rtxt = (self.domain_root / rrel).read_text("utf-8") if (rrel and (self.domain_root / rrel).is_file()) else ""
            rsha_cur = self._rubric_sha16(rrel)
            pfps = self._eff_pfps(gspec, s1["gates_state"], s1["package_id"], s1["state_record"], rubric_sha=rsha_cur)
            carried: List[str] = []
            items: List[Dict[str, Any]] = []
            for c in s1["target_cards"]:
                isc = self.enable_carried_pass and (pfps.get(c.id) == self._card_fp(c))
                if isc:
                    carried.append(c.id)
                    if focused:
                        items.append({"id": c.id, "object_type": c.object_type, "title": c.title, "status": c.status, "carried_pass": True, "locked": True})
                        continue
                c_arts = self._card_artifacts(c)
                items.append(
                    {
                        "id": c.id,
                        "object_type": c.object_type,
                        "title": c.title,
                        "status": c.status,
                        "review_round": int(c.meta.get("review_round") or 0),
                        "carried_pass": isc,
                        "locked": isc,
                        "upstream_ids": c.meta.get("upstream_ids") or [],
                        "constraint_ids": c.meta.get("constraint_ids") or [],
                        "meta": _meta_sig(c, skip_extra=self._skip_sha_fields(c)),
                        **({"sidecar_shas": list(c.meta["sidecar_shas"])} if c.meta.get("sidecar_shas") else {}),
                        **({"artifacts": c_arts} if c_arts else {}),
                        "body": c.body,
                    }
                )
            if is_rw:
                st = self.load_gates_state()
                rk = self._rkey(gate_id, s1["package_id"])
                ent = dict((st.get("records") or {}).get(rk) or {})
                ent.update({"active_pack_digest": s1["pack_digest"], "active_pack_exported_at": utc_now_iso(), "carried_pass_ids": carried})
                st.setdefault("records", {})[rk] = ent
                self._save_gates_state(st)
        ns, rn, rref, rm = self._review_rules(gspec)
        uncarried = [c.id for c in s1["target_cards"] if c.id not in carried]
        ex_ids = uncarried or [c.id for c in s1["target_cards"]][:1]
        alw_modes = ["subagent_blind"] if ns else ["subagent_blind", "self_checklist", "human_direct"]
        ptpl: Dict[str, Any] = {
            "pack_digest": s1["pack_digest"],
            "reviewer": "<独立只读Subagent标识>" if ns else "<独立Subagent标识；降级自检填当前作者>",
            **({"reviewer_ref": "<独立审阅会话或回执标识>"} if rref else {}),
            "review_mode": rm or "subagent_blind",
            "verdicts": {cid: ({"verdict": "pass|revise", "note": "<至少8字本卡专属核验依据或反例>"} if rn else "pass|revise") for cid in ex_ids},
        }
        rcontract = {
            "required_mode": rm or "subagent_blind",
            "allowed_modes": alw_modes,
            "forbid_self_review": ns,
            "allow_degraded_self_review": (not ns and self.allow_self_review),
            "require_verdict_note": rn,
            "require_reviewer_ref": rref,
            "required_verdict_ids": uncarried,
            "payload_template": ptpl,
        }
        shard_out: List[Dict[str, Any]] = []
        if shards >= 2 and uncarried:
            eff_n = min(int(shards), len(uncarried))
            for si in range(eff_n):
                cids_s = uncarried[(si * len(uncarried)) // eff_n : ((si + 1) * len(uncarried)) // eff_n]
                shard_out.append({
                    "shard_index": si + 1, "shard_count": eff_n, "card_ids": cids_s,
                    "payload_template": {**ptpl, "verdicts": {cid: ptpl["verdicts"][cid] for cid in cids_s if cid in ptpl["verdicts"]}},
                })
        return {
            "gate_id": gate_id, "gate_name": gspec.get("name", gate_id), "package_id": s1["package_id"],
            "focused": focused, "pack_digest": s1["pack_digest"], "rubric_path": rrel, "rubric_markdown": rtxt,
            "carried_pass_ids": carried, "uncarried_card_ids": uncarried, "review_contract": rcontract,
            **({"shards": shard_out} if shard_out else {}), "cards": items,
        }

    def record_review(
        self, gate_id: str, payload: Dict[str, Any], *, package_id: Optional[str] = None, actor: str = "Agent", partial: bool = False
    ) -> Dict[str, Any]:
        self.store.assert_writable()
        self.store.ensure_scope_dirs()
        if not isinstance(payload, dict): raise KernelError("E_INVALID_REVIEW_JSON", "record-review 载荷须为 JSON 对象")
        bad_k = sorted(set(payload.keys()) - _ALLOWED_REVIEW_KEYS)
        if bad_k:
            raise KernelError("E_UNKNOWN_REVIEW_FIELD", f"record-review 含非法顶层字段 {bad_k}；须通过 verdicts 逐卡提交结论，禁止用 decision/overall_verdict 笼统放行")
        with scope_write_lock(self.store.scope_root, self.store.system_dir_name):
            cards = self.store.scan_cards()
            s1 = self.evaluate_stage1(gate_id, cards, self._graph(cards), package_id=package_id, run_hooks=True, _memo={})
            if not s1["ok"]:
                raise KernelError(s1["error_code"], s1["failed_rule"], blame_ids=s1.get("blame_ids") or [])
            exp_d = s1["pack_digest"]
            sub_d = str(payload.get("pack_digest") or "").strip()
            if not sub_d or sub_d != exp_d:
                raise KernelError("E_PACK_DIGEST_MISMATCH", f"审阅包 16 位指纹不匹配（{sub_d!r} vs {exp_d!r}）")
            rev = str(payload.get("reviewer") or "").strip()
            exp_aut = str(payload.get("author") or "").strip()
            rmode = str(payload.get("review_mode") or "subagent_blind").strip()
            if not rev: raise KernelError("E_MISSING_REVIEWER", "record-review 须提供 reviewer")
            if rmode not in ("subagent_blind", "self_checklist", "human_direct"):
                raise KernelError("E_INVALID_REVIEW_MODE", f"非法 review_mode '{rmode}'")

            gspec = self.gates_by_id[gate_id]
            ns, rn, rref, req_rm = self._review_rules(gspec)
            c_authors = {
                str(c.meta.get(k) or "").strip()
                for c in s1["target_cards"]
                for k in ("created_by", "updated_by")
                if str(c.meta.get(k) or "").strip()
            }
            aut_set = ({exp_aut} if exp_aut else set()) | c_authors | ({actor} if not c_authors else set())
            aut = exp_aut or next((a for a in sorted(c_authors) if a.casefold() != "agent"), next(iter(sorted(c_authors)), actor))
            rev_cf = rev.casefold()
            aut_cf = {a.casefold() for a in aut_set if a}
            act_cf = str(actor or "").strip().casefold()
            c_aut_cf = {a.casefold() for a in c_authors if a and a.casefold() != "agent"}

            if (req_rm == "subagent_blind" or ns) and rmode != "subagent_blind":
                raise KernelError("E_SELF_REVIEW_FORBIDDEN", f"门禁 {gate_id} 强制要求独立只读盲审（subagent_blind），禁止降级为 {rmode}")
            if ns or rmode == "subagent_blind":
                if rev_cf in aut_cf or rev_cf == "agent":
                    raise KernelError("E_SELF_REVIEW_FORBIDDEN", f"独立盲审禁止作者自审或泛指 Agent 充当审阅人（reviewer={rev!r}）")
                if act_cf and act_cf != "agent" and act_cf in c_aut_cf:
                    raise KernelError("E_SELF_REVIEW_FORBIDDEN", f"卡片作者 '{actor}' 禁止代为提交独立盲审结论")
                if act_cf and act_cf != "agent" and rev_cf != act_cf:
                    raise KernelError("E_REVIEWER_ACTOR_MISMATCH", f"独立盲审调用方 --actor '{actor}' 须与载荷 reviewer '{rev}' 一致")
            elif rev_cf == aut.casefold() and (not self.allow_self_review or rmode not in ("self_checklist", "human_direct")):
                raise KernelError("E_SELF_REVIEW_FORBIDDEN", "独立盲审要求 reviewer != author")

            rec = s1["state_record"]
            vraw = payload.get("verdicts")
            if not isinstance(vraw, dict):
                raise KernelError("E_INVALID_VERDICTS", "record-review 须提供 payload.verdicts 逐卡字典")
            tids = {c.id for c in s1["target_cards"]}
            unk_v = sorted(set(vraw.keys()) - tids)
            if unk_v: raise KernelError("E_UNKNOWN_VERDICT_CARD", f"verdicts 包含非门禁 {gate_id} 待审卡号：{', '.join(unk_v)}")
            rsha_cur = self._rubric_sha16(s1["rubric"])
            pfps = self._eff_pfps(gspec, s1["gates_state"], s1["package_id"], rec, rubric_sha=rsha_cur)
            locked = {c.id for c in s1["target_cards"] if self.enable_carried_pass and pfps.get(c.id) == self._card_fp(c)}
            uncarried_ids = [c.id for c in s1["target_cards"] if c.id not in locked]
            for cid in locked:
                if cid in vraw:
                    lv = str(vraw[cid].get("verdict") if isinstance(vraw[cid], dict) else vraw[cid]).strip().lower()
                    if lv not in ("pass", "approved", "ok", "carried_pass"):
                        raise KernelError("E_CARRIED_PASS_LOCKED", f"卡片 {cid} 为 carried_pass 锁定卡，禁止次轮改判退回", blame_ids=[cid])
            if partial and not [k for k in vraw if k not in locked] and uncarried_ids:
                raise KernelError("E_INVALID_VERDICTS", "record-review --partial 分片载荷至少须包含 1 张非锁定待审卡片结论")
            if not partial:
                miss_v = [cid for cid in uncarried_ids if cid not in vraw]
                if miss_v or (s1["target_cards"] and not locked and not vraw):
                    bl = miss_v or sorted(tids)
                    raise KernelError("E_INCOMPLETE_VERDICTS", f"verdicts 必须显式覆盖全部非锁定待审卡片（缺漏：{', '.join(bl)}）", blame_ids=bl)

            def _validate_verdict_map(vmap: Dict[str, Any]) -> Dict[str, str]:
                nc: Dict[str, List[str]] = {}
                pv: Dict[str, str] = {}
                for c in s1["target_cards"]:
                    if c.id in locked or c.id not in vmap: continue
                    ve = vmap[c.id]
                    vs = str(ve.get("verdict") if isinstance(ve, dict) else ve).strip().lower()
                    vn = str((ve.get("note") or ve.get("reason") or ve.get("counterexample") or "") if isinstance(ve, dict) else "").strip()
                    if vs not in _VALID_VERDICTS:
                        raise KernelError("E_INVALID_VERDICT_VALUE", f"卡片 {c.id} 结论 '{vs}' 非法（可选：pass | revise）", blame_ids=[c.id])
                    if rn and (not isinstance(ve, dict) or len(vn) < 8):
                        raise KernelError("E_MISSING_VERDICT_EVIDENCE", f"门禁 {gate_id} 要求逐卡提供不少于 8 字的具体审阅依据或反例（卡片 {c.id} 缺少有效 note）", blame_ids=[c.id])
                    if rn:
                        nc.setdefault(re.sub(r"\s+", " ", _ID_NORM_RE.sub("#", vn)).strip().casefold(), []).append(c.id)
                    pv[c.id] = vs
                dg = next((ids for ids in nc.values() if len(ids) >= 3), None)
                if rn and dg:
                    raise KernelError("E_TEMPLATED_VERDICT_NOTE", f"门禁 {gate_id} 检出 {len(dg)} 张卡片机械复用同一句审阅套话（{', '.join(dg[:4])}），请逐卡写明具体业务依据或反例", blame_ids=dg)
                return pv

            parsed_v = _validate_verdict_map(vraw)
            if rref and (rmode == "subagent_blind" or ns) and len(str(payload.get("reviewer_ref") or "").strip()) < 4:
                raise KernelError("E_MISSING_REVIEWER_REF", f"门禁 {gate_id} 要求提供不少于 4 字符的独立审阅溯源标识 reviewer_ref（如子代理会话 ID）")
            if ns and (not act_cf or act_cf == "agent"):
                raise KernelError("E_SELF_REVIEW_FORBIDDEN", "强制独立盲审门禁要求显式提供非泛指调用方 --actor（且须与载荷 reviewer 一致），禁止缺省或以 'Agent' 提交")
            rk_slug = self._rkey(gate_id, s1["package_id"]).replace("::", "__")
            part_rel = f"{self.store.system_dir_name}/state/reviews/{rk_slug}-{exp_d}.partial.json"
            part_p = self.store.scope_root / part_rel
            shards_log: List[Dict[str, Any]] = []
            if partial:
                pstate = _read_json_obj(part_p) if (part_p.is_file() and not is_link_or_junction(part_p)) else {}
                merged_v: Dict[str, Any] = dict(pstate.get("verdicts") or {}) if pstate.get("pack_digest") == exp_d else {}
                shards_log = list(pstate.get("shards") or []) if pstate.get("pack_digest") == exp_d else []
                rref_s = str(payload.get("reviewer_ref") or "")
                sub_cids = [c.id for c in s1["target_cards"] if c.id not in locked and c.id in vraw]
                for cid in sub_cids:
                    ve = vraw[cid]
                    merged_v[cid] = {**(ve if isinstance(ve, dict) else {"verdict": ve}), "reviewer": rev, **({"reviewer_ref": rref_s} if rref_s else {})}
                parsed_v = _validate_verdict_map(merged_v)
                shards_log.append({"reviewer": rev, "reviewer_ref": rref_s, "actor": actor, "review_mode": rmode, "recorded_at": utc_now_iso(), "card_ids": sub_cids})
                rem_ids = [cid for cid in uncarried_ids if cid not in merged_v]
                if rem_ids:
                    atomic_write_text(part_p, json.dumps({"gate_id": gate_id, "package_id": s1["package_id"], "pack_digest": exp_d, "updated_at": utc_now_iso(), "shards": shards_log, "verdicts": merged_v}, ensure_ascii=False, indent=2) + "\n")
                    return {
                        "gate_id": gate_id, "package_id": s1["package_id"], "review_status": "PARTIAL_RECORDED",
                        "partial": True, "finalized": False, "review_mode": rmode, "review_mode_label": _rmode_label(rmode),
                        "is_independent_blind_review": (rmode == "subagent_blind"), "pack_digest": exp_d,
                        "recorded_card_ids": sub_cids, "covered_count": len(uncarried_ids) - len(rem_ids),
                        "total_uncarried": len(uncarried_ids), "remaining_card_ids": rem_ids,
                        "reviewers": list(dict.fromkeys(str(s.get("reviewer") or "") for s in shards_log if s.get("reviewer"))),
                        "partial_receipt": part_rel,
                    }
                vraw = merged_v

            nfps = dict(pfps)
            failed: List[str] = []
            esc: List[str] = []
            crounds = dict(rec.get("card_rounds") or {})
            for c in s1["target_cards"]:
                fp = self._card_fp(c)
                if c.id in locked or parsed_v.get(c.id) in ("pass", "approved", "ok"):
                    nfps[c.id] = fp
                else:
                    failed.append(c.id)
                    nfps.pop(c.id, None)
                    nr = max(int(c.meta.get("review_round") or 0), int(crounds.get(c.id, 0))) + 1
                    crounds[c.id] = c.meta["review_round"] = nr
                    self._persist_meta(c)
                    if nr >= self.max_rounds:
                        esc.append(c.id)

            st = self.load_gates_state()
            rk = self._rkey(gate_id, s1["package_id"])
            ent = dict((st.get("records") or {}).get(rk) or {})
            now_s = utc_now_iso()
            rstat = ("ESCALATED" if esc else "REVISE_REQUIRED") if failed else "PASS"
            rcp_rel = f"{self.store.system_dir_name}/state/reviews/{rk.replace('::', '__')}-{exp_d}.json"
            is_blind = rmode == "subagent_blind"
            rlbl = _rmode_label(rmode)
            all_revs = list(dict.fromkeys([*(str(s.get("reviewer") or "") for s in shards_log if s.get("reviewer")), rev]))
            rev_summary = ",".join(all_revs)
            atomic_write_text(
                self.store.scope_root / rcp_rel,
                json.dumps({
                    "gate_id": gate_id, "package_id": s1["package_id"], "pack_digest": exp_d, "reviewer": rev_summary,
                    "reviewers": all_revs, "reviewer_ref": str(payload.get("reviewer_ref") or ""), "author": aut,
                    "actor": actor, "review_mode": rmode, "review_mode_label": rlbl,
                    "is_independent_blind_review": is_blind, "review_status": rstat, "recorded_at": now_s,
                    "notes": str(payload.get("notes") or ""), **({"shards": shards_log} if shards_log else {}), "verdicts": vraw,
                }, ensure_ascii=False, indent=2) + "\n",
            )
            if part_p.is_file() and not is_link_or_junction(part_p):
                try:
                    part_p.unlink()
                except OSError:
                    pass
            ent.update(
                {
                    "passed_card_fingerprints": nfps,
                    "last_rubric_sha": rsha_cur,
                    "card_rounds": crounds,
                    "last_reviewer": rev_summary,
                    "last_review_mode": rmode,
                    "last_review_mode_label": rlbl,
                    "is_independent_blind_review": is_blind,
                    "last_review_receipt": rcp_rel,
                    "updated_at": now_s,
                }
            )
            if failed:
                ent.update({"review_status": rstat, "reviewed_pack_digest": "", **({"escalated_pack_digest": exp_d} if rstat == "ESCALATED" else {})})
                st.setdefault("records", {})[rk] = ent
                self._save_gates_state(st)
                if esc:
                    raise KernelError("E_REVIEW_ESCALATED_3_ROUNDS", f"卡片 {', '.join(esc)} 连续满 {self.max_rounds} 轮门禁审阅未过，已熔断升级交人类裁决",
                        input_required=True, blame_ids=esc, extra={"escalated": True, "card_rounds": crounds})
                return {
                    "gate_id": gate_id,
                    "package_id": s1["package_id"],
                    "review_status": "REVISE_REQUIRED",
                    "review_mode": rmode,
                    "review_mode_label": rlbl,
                    "is_independent_blind_review": is_blind,
                    "failed_ids": failed,
                    "carried_pass_locked": sorted(locked),
                    "card_rounds": crounds,
                    "review_receipt": rcp_rel,
                }

            ent.update({"review_status": "PASS", "reviewed_pack_digest": exp_d, "ignore_inherit_pass": False})
            ent.pop("escalated_pack_digest", None)
            rv_dir = self.store.scope_root / self.store.system_dir_name / "state/reviews"
            if rv_dir.is_dir() and not is_link_or_junction(rv_dir):
                for pp_r in rv_dir.glob(f"{rk.replace('::', '__')}-*.partial.json"):
                    if pp_r.is_file() and not is_link_or_junction(pp_r):
                        pp_r.unlink(missing_ok=True)
            st.setdefault("records", {})[rk] = ent
            self._save_gates_state(st)
            nh = bool(gspec.get("human_signoff_required"))
            am, hr = self._authority(gate_id)
            return {
                "gate_id": gate_id,
                "package_id": s1["package_id"],
                "review_status": "PASS",
                "review_mode": rmode,
                "review_mode_label": rlbl,
                "is_independent_blind_review": is_blind,
                "gate_status": "AWAITING_HUMAN_SIGNOFF" if nh else "PASS",
                "pack_digest": exp_d,
                "review_receipt": rcp_rel,
                "authority_mode": am,
                "halt_required": True if nh else hr,
                "open_questions_deferred": s1["open_questions_deferred"],
            }

    def reset_review(self, gate_id: str, *, package_id: Optional[str] = None, by: str = "Agent", note: str = "") -> Dict[str, Any]:
        self.store.assert_writable()
        self.store.ensure_scope_dirs()
        if not note.strip(): raise KernelError("E_MISSING_NOTE", "reset-review 须通过 --note 说明重审原因")
        if gate_id not in self.gates_by_id: raise KernelError("E_UNKNOWN_GATE", f"未知的门禁编号 '{gate_id}'")
        with scope_write_lock(self.store.scope_root, self.store.system_dir_name):
            cards = self.store.scan_cards()
            gs_r = self.gates_by_id[gate_id]
            if str(gs_r.get("gate_scope") or "instance") == "package":
                pkg_c = self._resolve_pkg(gs_r, cards, package_id)
                eff_pkg = pkg_c.id if pkg_c else None
            elif package_id:
                eff_pkg, _, _ = self._resolve_closure_target(cards, self._graph(cards), package_id)
            else:
                eff_pkg = None
            st = self.load_gates_state()
            rk = self._rkey(gate_id, eff_pkg)
            ent = dict((st.get("records") or {}).get(rk) or {})
            owner = eff_pkg or f"GATE-{gate_id}"
            if ent.get("frozen_release") and any(owner in _frozen_owners(c.meta.get("frozen_by_package")) for c in cards.values()):
                raise KernelError("E_GATE_FROZEN", f"门禁 {gate_id} 已冻结，须先执行 reopen-revision 解冻后再重审")
            cleared = sorted((ent.get("passed_card_fingerprints") or {}).keys())
            crounds = dict(ent.get("card_rounds") or {})
            ent.update(
                {
                    "passed_card_fingerprints": {},
                    "signed_card_fingerprints": {},
                    "carried_pass_ids": [],
                    "ignore_inherit_pass": True,
                    "review_status": "RESET",
                    "reviewed_pack_digest": "",
                    "human_signoff": False,
                    "signoff_pack_digest": "",
                    "card_rounds": crounds,
                    "reset_by": by,
                    "reset_note": note,
                    "reset_at": utc_now_iso(),
                }
            )
            st.setdefault("records", {})[rk] = ent
            self._save_gates_state(st)
            return {"gate_id": gate_id, "package_id": eff_pkg, "cleared_card_ids": cleared,
                "preserved_card_rounds": crounds, "reset_by": by, "note": note}

    def _sync_gate_digests(
        self,
        st: Dict[str, Any],
        cards: Dict[str, CardRecord],
        eff_pkg: Optional[str],
        cur_gate: str = "",
        *,
        mutated_ids: Optional[Set[str]] = None,
        old_cards: Optional[Dict[str, CardRecord]] = None,
    ) -> None:
        recs = st.setdefault("records", {})
        mut_set = set(mutated_ids or ())
        for ugid in self.gate_order:
            ugs = self.gates_by_id[ugid]
            urk = self._rkey(ugid, eff_pkg if str(ugs.get("gate_scope") or "instance") == "package" else None)
            uent = recs.get(urk)
            if not isinstance(uent, dict) or (ugid != cur_gate and uent.get("review_status") != "PASS"): continue
            upkg = cards.get(eff_pkg) if (eff_pkg and str(ugs.get("gate_scope") or "instance") == "package") else None
            urob = [str(x) for x in (ugs.get("required_objects") or [])]
            urub = str(ugs.get("rubric") or "")
            if ugs.get("conditional_checks"):
                uctx = self._eval_ctx(cards, upkg)
                for cd in ugs["conditional_checks"]:
                    try:
                        if eval_expr(str(cd["when"]), uctx, auto_blame=False).passed:
                            urob.extend(str(x) for x in (cd.get("required_objects") or []))
                            if cd.get("rubric"):
                                urub = str(cd["rubric"])
                    except ExprError:
                        pass
            utcs = self._target_cards(ugs, cards, upkg, urob)
            if ugid != cur_gate:
                if not mut_set or not any(tc.id in mut_set for tc in utcs): continue
                if old_cards is not None:
                    old_utcs = self._target_cards(ugs, old_cards, old_cards.get(eff_pkg) if upkg else None, urob)
                    old_dig = self._pack_digest(ugid, upkg.id if upkg else None, urub, old_utcs)
                    if uent.get("reviewed_pack_digest") and uent["reviewed_pack_digest"] != old_dig: continue
                    if uent.get("human_signoff") is True and uent.get("signoff_pack_digest") and uent["signoff_pack_digest"] != old_dig:
                        continue
                upfps_chk = dict(uent.get("passed_card_fingerprints") or {})
                if any(tc.id not in mut_set and upfps_chk.get(tc.id) != self._card_fp(tc) for tc in utcs): continue
            udig = self._pack_digest(ugid, upkg.id if upkg else None, urub, utcs)
            upfps = dict(uent.get("passed_card_fingerprints") or {})
            for tc in utcs:
                if tc.id in mut_set or ugid == cur_gate:
                    upfps[tc.id] = self._card_fp(tc)
            uent["passed_card_fingerprints"] = upfps
            if uent.get("review_status") == "PASS":
                uent["reviewed_pack_digest"] = udig
            if uent.get("human_signoff") is True:
                uent["signoff_pack_digest"] = udig
                sfps_u = dict(uent.get("signed_card_fingerprints") or {})
                for tc in utcs:
                    if tc.id in mut_set or ugid == cur_gate:
                        sfps_u[tc.id] = self._card_fp(tc)
                if sfps_u:
                    uent["signed_card_fingerprints"] = sfps_u

    def human_signoff(
        self,
        gate_id: str,
        *,
        by: str,
        note: str = "",
        package_id: Optional[str] = None,
        expected_digest: str = "",
    ) -> Dict[str, Any]:
        self.store.assert_writable()
        self.store.ensure_scope_dirs()
        if not by.strip(): raise KernelError("E_MISSING_SIGNER", "human-signoff 须提供签批人 --by")
        with scope_write_lock(self.store.scope_root, self.store.system_dir_name):
            cards = self.store.scan_cards()
            s1 = self.evaluate_stage1(gate_id, cards, self._graph(cards), package_id=package_id, run_hooks=True, _memo={})
            if not s1["ok"]:
                raise KernelError(s1["error_code"], s1["failed_rule"], blame_ids=s1.get("blame_ids") or [])
            rec, dig = s1["state_record"], s1["pack_digest"]
            if expected_digest and expected_digest.strip() != dig:
                raise KernelError("E_PACK_DIGEST_MISMATCH", f"签批摘要不匹配（{expected_digest!r} vs {dig!r}），请重新核验最新门禁包")
            if s1["rubric"]:
                if rec.get("review_status") not in ("PASS", "ESCALATED"):
                    raise KernelError("E_REVIEW_BEFORE_SIGNOFF", f"门禁 {gate_id} 尚未完成盲审")
                if rec.get("review_status") == "PASS" and rec.get("reviewed_pack_digest") != dig:
                    raise KernelError("E_PACK_DIGEST_MISMATCH", "盲审后卡片或关联外部制品已变动，请重新盲审")
                if rec.get("review_status") == "ESCALATED" and rec.get("escalated_pack_digest") and rec.get("escalated_pack_digest") != dig:
                    raise KernelError("E_PACK_DIGEST_MISMATCH", "升级裁决后卡片或关联外部制品已变动，请重新盲审后再签批")

            eff_pkg, rel_info, st = s1["package_id"], None, self.load_gates_state()
            _kstore.append_devlog_record(self.store.scope_root, self.store.system_dir_name, {"ts": utc_now_iso(), "action": f"gate:signoff:{gate_id}", "actor": by, "trace": "", "summary": f"signed {gate_id}", "self_verdict": "SUBMITTED", "verifier_verdict": "HUMAN_APPROVED"})
            if self.gates_by_id[gate_id].get("freeze_on_signoff"):
                rel_info, dig, cards = self._freeze(gate_id, cards, eff_pkg, dig, by, note, st)
            rk = self._rkey(gate_id, eff_pkg)
            ent = dict((st.get("records") or {}).get(rk) or {})
            sfps_now = {**dict(ent.get("signed_card_fingerprints") or {}),
                **{(cards[tc.id] if tc.id in cards else tc).id: self._card_fp(cards[tc.id] if tc.id in cards else tc) for tc in s1["target_cards"]}}
            ent.update({"human_signoff": True, "signoff_by": by, "signoff_note": note, "signoff_at": utc_now_iso(), "signoff_pack_digest": dig, "signed_card_fingerprints": sfps_now, **({"frozen_release": rel_info} if rel_info else {})})
            if s1["rubric"]:
                pfps_now = {**dict(ent.get("passed_card_fingerprints") or {}), **sfps_now}
                ent.update({"review_status": "PASS", "reviewed_pack_digest": dig, "passed_card_fingerprints": pfps_now})
                ent.pop("escalated_pack_digest", None)
            st.setdefault("records", {})[rk] = ent
            self._save_gates_state(st)
            self.store._project_views("gate_signoff", {"gate_id": gate_id, "by": by}, cards)
            am, hr = self._authority(gate_id)
            return {"gate_id": gate_id, "package_id": eff_pkg, "gate_status": "PASS", "human_signoff": True,
                "signoff_by": by, "pack_digest": dig, "frozen_release": rel_info, "authority_mode": am, "halt_required": hr}

    def _freeze(
        self,
        gate_id: str,
        cards: Dict[str, CardRecord],
        pkg_id: Optional[str],
        dig: str,
        signer: str,
        note: str,
        st: Dict[str, Any],
    ) -> Tuple[Dict[str, Any], str, Dict[str, CardRecord]]:
        owner = pkg_id or f"GATE-{gate_id}"
        pkg_c = cards.get(pkg_id) if pkg_id else None
        psp = self.store.objects.get(pkg_c.object_type) if pkg_c else {}
        pp_cfg = (psp or {}).get("package_policy") if isinstance((psp or {}).get("package_policy"), Mapping) else {}
        frules = [r for r in (pp_cfg.get("freeze_rules") or []) if isinstance(r, Mapping)]
        tmap = self._build_token_map(cards)
        if pkg_c is not None:
            tids = {
                pkg_c.id,
                *(self._resolve_ref_id(m, cards, tmap=tmap) for mf in self._pkg_member_fields(pkg_c) for m in (pkg_c.meta.get(mf) or [])),
                *(
                    c.id
                    for c in cards.values()
                    if any(self._resolve_ref_id(u, cards, tmap=tmap) == pkg_c.id for u in (c.meta.get("upstream_ids") or []))
                ),
            }
        else:
            tids = {cid for cid, c in cards.items() if c.status not in COLD_STATUSES}

        old_cards = _clone_cards_shallow(cards)
        forig = st.setdefault("frozen_origins", {})
        fids: List[str] = []
        prior_sts: Dict[str, str] = {}
        mut_ids: Set[str] = set()
        for cid in sorted(tids):
            c = cards.get(cid)
            if not c or c.status in COLD_STATUSES: continue
            asts = [str(s) for s in ((self.store.objects.get(c.object_type) or {}).get("statuses") or [])]
            if pkg_c is None or c.id == pkg_c.id or not frules:
                should_lock, target_st = True, ""
            else:
                should_lock, target_st = False, ""
                for fr in frules:
                    ftypes = {str(t).strip() for t in (fr.get("types") or []) if str(t).strip()}
                    if not ftypes or c.object_type in ftypes:
                        if fr.get("lock"):
                            should_lock = True
                        if fr.get("transition_to"):
                            target_st = str(fr["transition_to"]).strip()
            mutated = False
            if should_lock:
                if c.status != "frozen":
                    prior_sts[c.id] = c.status
                    forig.setdefault(c.id, c.status)
                elif c.id in forig:
                    prior_sts[c.id] = str(forig[c.id])
                owners = _frozen_owners(c.meta.get("frozen_by_package"))
                if owner not in owners:
                    owners.append(owner)
                c.meta["frozen_by_package"] = ",".join(owners)
                fids.append(c.id)
                mut_ids.add(c.id)
                mutated = True
                if "frozen" in asts:
                    c.meta["status"] = c.status = "frozen"
            if target_st and target_st in asts:
                c.meta["status"] = c.status = target_st
                mut_ids.add(c.id)
                mutated = True
            if mutated:
                self._persist_meta(c)

        ncards = cards
        self._sync_gate_digests(st, ncards, pkg_id, gate_id, mutated_ids=mut_ids, old_cards=old_cards)
        self._save_gates_state(st)
        sa = self.evaluate_stage1(gate_id, ncards, self._graph(ncards), package_id=pkg_id, run_hooks=False, _memo={})
        final_dig = sa["pack_digest"] if sa["ok"] else dig
        base_d = (
            (self.store.scope_root / str(self.store.objects[pkg_c.object_type]["dir"]).strip("/"))
            if pkg_c
            else (self.store.scope_root / self.store.system_dir_name)
        )
        bdir = assert_within_fence(base_d, (base_d / pkg_c.id / "release" / final_dig) if pkg_c else (base_d / "releases" / gate_id / final_dig))
        bdir.mkdir(parents=True, exist_ok=True)
        csums: Dict[str, str] = {}
        art_mf: List[Dict[str, Any]] = []
        for cid in sorted(tids):
            c = ncards.get(cid)
            if c and (self.store.scope_root / c.rel_path).is_file():
                rb = (self.store.scope_root / c.rel_path).read_bytes()
                atomic_write_bytes(bdir / f"{c.id}.md", rb)
                csums[f"{c.id}.md"] = sha256_16(rb)
            if c is not None:
                smeta = self._sidecar_rel_meta(c)
                for arel, asha in self._card_artifacts(c, strict=True).items():
                    asrc = assert_within_fence(self.store.scope_root, self.store.scope_root / arel)
                    if asrc.is_file():
                        sm_hit = smeta.get(arel) or next((sv for sk, sv in smeta.items() if sv.get("kind") == "dir" and arel.startswith(f"{sk}/")), {})
                        if sm_hit.get("hidden_from_export"):
                            art_mf.append({"path": arel, "sha256": asha, "source_card": cid, **sm_hit, "omitted_from_release_copy": True})
                            continue
                        adst = assert_within_fence(bdir, bdir / "artifacts" / arel)
                        adst.parent.mkdir(parents=True, exist_ok=True)
                        rba = asrc.read_bytes()
                        atomic_write_bytes(adst, rba)
                        csums[f"artifacts/{arel}"] = sha256_16(rba)
                        art_mf.append({"path": arel, "sha256": asha, "source_card": cid, **sm_hit})

        dl_head = _kstore.read_devlog_head(self.store.scope_root, self.store.system_dir_name)
        mf_obj = {
            "schema": "gewu.release-pack/v2", "domain": self.cfg["domain_id"], "scope": self.store.scope_id,
            "gate_id": gate_id, "package_id": owner, "pack_digest": final_dig, "signed_by": signer,
            "note": note, "frozen_at": utc_now_iso(), "frozen_ids": fids, "prior_statuses": prior_sts,
            "devlog_head": dl_head, "checksums": csums, **({"artifacts": art_mf} if art_mf else {}),
        }
        atomic_write_text(bdir / "manifest.json", json.dumps(mf_obj, ensure_ascii=False, indent=2) + "\n")
        return (
            {
                "package_id": owner, "pack_digest": final_dig, "frozen_ids": fids, "prior_statuses": prior_sts,
                "devlog_head": dl_head, **({"artifacts": art_mf} if art_mf else {}),
                "release_uri": f"vol://{self.cfg['domain_id']}/{self.store.scope_id}/{bdir.relative_to(self.store.scope_root).as_posix()}",
            },
            final_dig,
            ncards,
        )

    def reopen_revision(self, gate_id: str, *, package_id: Optional[str] = None, by: str = "Agent", note: str = "") -> Dict[str, Any]:
        self.store.assert_writable()
        if not note.strip(): raise KernelError("E_MISSING_NOTE", "reopen-revision 须通过 --note 说明返修原因")
        with scope_write_lock(self.store.scope_root, self.store.system_dir_name):
            cards = self.store.scan_cards()
            gspec = self.gates_by_id.get(gate_id)
            if not gspec: raise KernelError("E_UNKNOWN_GATE", f"未知的门禁编号 '{gate_id}'")
            pkg_c = self._resolve_pkg(gspec, cards, package_id)
            eff_pkg = pkg_c.id if pkg_c else None
            owner = eff_pkg or f"GATE-{gate_id}"
            unf: List[str] = []
            kept: List[str] = []
            st = self.load_gates_state()
            rk = self._rkey(gate_id, eff_pkg)
            ent = dict((st.get("records") or {}).get(rk) or {})
            has_frozen = any(owner in _frozen_owners(c.meta.get("frozen_by_package")) for c in cards.values())
            if not has_frozen and not ent.get("frozen_release") and ent.get("human_signoff") is not True:
                raise KernelError("E_GATE_NOT_FROZEN", f"门禁 {gate_id} 未处于已冻结或已签批态，禁止执行 reopen-revision")

            other_locks: Dict[str, List[str]] = {}
            for rk2, r2 in (st.get("records") or {}).items():
                if rk2 == rk or not isinstance(r2, dict) or r2.get("human_signoff") is not True or not isinstance(r2.get("frozen_release"), dict):
                    continue
                pk2 = str(r2["frozen_release"].get("package_id") or "").strip()
                if pk2 and pk2 != owner:
                    for fid2 in r2["frozen_release"].get("frozen_ids") or []:
                        other_locks.setdefault(str(fid2), []).append(pk2)

            old_cards = _clone_cards_shallow(cards)
            forig = st.get("frozen_origins") if isinstance(st.get("frozen_origins"), dict) else {}
            pmap = ((ent.get("frozen_release") or {}).get("prior_statuses") or {}) if isinstance(ent.get("frozen_release"), dict) else {}
            for c in sorted(cards.values(), key=lambda x: x.id):
                owners = _frozen_owners(c.meta.get("frozen_by_package"))
                if owner in owners:
                    rem = list(dict.fromkeys([*(x for x in owners if x != owner), *(other_locks.get(c.id) or ())]))
                    if rem:
                        c.meta["frozen_by_package"] = ",".join(rem)
                        self._persist_meta(c)
                        kept.append(c.id)
                    else:
                        c.meta["frozen_by_package"] = ""
                        sts = [str(s) for s in ((self.store.objects.get(c.object_type) or {}).get("statuses") or ["active"])]
                        orig_st = str(forig.pop(c.id, "") or pmap.get(c.id) or "")
                        if c.status == "frozen" and sts:
                            if orig_st and orig_st != "frozen" and orig_st in sts:
                                c.meta["status"] = c.status = orig_st
                            else:
                                c.meta["status"] = c.status = "in_review" if "in_review" in sts else sts[0]
                        self._persist_meta(c)
                        unf.append(c.id)

            ncards = cards
            ent.update({"human_signoff": False, "signoff_pack_digest": "", "reopened_by": by, "reopen_note": note, "reopened_at": utc_now_iso()})
            st.setdefault("records", {})[rk] = ent
            self._sync_gate_digests(st, ncards, eff_pkg, mutated_ids=set(unf), old_cards=old_cards)
            self._save_gates_state(st)
            self.store._project_views("reopen_revision", {"gate_id": gate_id, "unfrozen_ids": unf}, ncards)
            return {"gate_id": gate_id, "package_id": owner, "unfrozen_ids": unf,
                **({"still_frozen_ids": kept} if kept else {}), "reopened_by": by, "note": note}

    def _persist_meta(self, card: CardRecord) -> None:
        sp = self.store.objects.get(card.object_type) or {}
        card.meta["updated_at"] = utc_now_iso()
        old_rel = card.rel_path
        trel = (self.store._layout_path(sp, card.id, card.title, card.status, old_rel, None, card.meta) if sp.get("status_buckets") else old_rel)
        pdir = self.store._card_fence(sp, trel)
        dst = assert_within_fence(pdir, self.store.scope_root / trel)
        serialized = serialize_card_markdown(card.meta, card.body, auto_footer=card.auto_footer,
            extra_field_order=self.store._field_order(card.object_type))
        _atomic_write_card_with_case_rename((self.store.scope_root / old_rel) if trel != old_rel else None,
            dst, serialized, cleanup_stop_root=self.store._card_fence(sp, old_rel))
        card.rel_path = trel

    def _scan_wbs(self, workspace_root: Optional[Path] = None) -> List[Dict[str, str]]:
        out: List[Dict[str, str]] = []
        seen: Set[str] = set()
        roots: List[Tuple[Path, str]] = [(self.store.scope_root / self.store.system_dir_name / "tmp", f"{self.store.system_dir_name}/tmp")]
        if workspace_root is not None and self.store.scope_id:
            alias = str(self.cfg.get("cli_alias") or self.domain_root.name.lower())
            roots.append((workspace_root / ".runtime/workbenches" / alias / self.store.scope_id, f".runtime/workbenches/{alias}/{self.store.scope_id}"))
        for td, pref in roots:
            if not td.is_dir() or is_link_or_junction(td): continue
            for mp in sorted(td.glob("wb-*/workbench.json")):
                if is_link_or_junction(mp) or is_link_or_junction(mp.parent): continue
                try:
                    d = json.loads(mp.read_text("utf-8"))
                    wid = str(d.get("id") or mp.parent.name)
                    if wid in seen: continue
                    seen.add(wid)
                    out.append(
                        {
                            "id": wid,
                            "title": str(d.get("title") or ""),
                            "created_at": str(d.get("created_at") or ""),
                            "rel_dir": f"{pref}/{mp.parent.name}",
                        }
                    )
                except (OSError, json.JSONDecodeError):
                    pass
        return out

    def workbench_alert(self, workspace_root: Optional[Path] = None) -> Optional[Dict[str, Any]]:
        wbs = self._scan_wbs(workspace_root)
        tot_b = 0
        oldest_h = 0.0
        now = datetime.now(timezone.utc)
        dirs: List[Path] = [self.store.scope_root / self.store.system_dir_name / "tmp"]
        if workspace_root is not None and self.store.scope_id:
            alias = str(self.cfg.get("cli_alias") or self.domain_root.name.lower())
            dirs.append(workspace_root / ".runtime/workbenches" / alias / self.store.scope_id)
        for bd in dirs:
            if not bd.is_dir() or is_link_or_junction(bd): continue
            for sub in bd.iterdir():
                if is_link_or_junction(sub) or not sub.is_dir() or not (sub.name.startswith("wb-") or sub.name == "_spills"):
                    continue
                for fp in sub.rglob("*"):
                    if fp.is_file() and not is_link_or_junction(fp):
                        try:
                            tot_b += fp.stat().st_size
                        except OSError:
                            pass
        for w in wbs:
            dt = _p_iso(w.get("created_at") or "")
            if dt is not None:
                oldest_h = max(oldest_h, max(0.0, (now - dt).total_seconds() / 3600.0))
        if len(wbs) < 3 and tot_b <= 10 * 1024 * 1024 and oldest_h < 24.0: return None
        act = f"./gewu.command {self.cfg['cli_alias']} status --scope {self.store.scope_id}"
        return {
            "code": "WORKBENCH_ACCUMULATED",
            "level": "warn",
            "blame_ids": [w["id"] for w in wbs[:5]],
            "metric": {"active_workbenches": len(wbs), "total_bytes": tot_b, "oldest_hours": round(oldest_h, 1)},
            "message": f"作用域 {self.store.scope_id} 草稿区积压（在途工作台 {len(wbs)} 个，占用 {tot_b} 字节，最老存活 {round(oldest_h, 1)} 小时）",
            "action": act,
        }

    def last_round_alert(
        self,
        gate_id: str,
        cards: Optional[Dict[str, CardRecord]] = None,
        *,
        package_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        if not gate_id or gate_id not in self.gates_by_id or self.max_rounds < 2: return None
        gspec = self.gates_by_id[gate_id]
        cmap = cards if cards is not None else self.store.scan_cards()
        try:
            pkg_c = self._resolve_pkg(gspec, cmap, package_id)
        except KernelError:
            return None
        eff_pkg = pkg_c.id if pkg_c else None
        req_objs = [str(x) for x in (gspec.get("required_objects") or [])]
        rubric = str(gspec.get("rubric") or "")
        if gspec.get("conditional_checks"):
            ctx = self._eval_ctx(cmap, pkg_c)
            for cd in gspec.get("conditional_checks") or []:
                try:
                    if eval_expr(str(cd["when"]), ctx, auto_blame=False).passed:
                        req_objs.extend(str(x) for x in (cd.get("required_objects") or []))
                        if cd.get("rubric"):
                            rubric = str(cd["rubric"])
                except ExprError:
                    pass
        if not rubric: return None
        tcards = self._target_cards(gspec, cmap, pkg_c, req_objs)
        if not tcards: return None
        gstate = self.load_gates_state()
        rec = (gstate.get("records") or {}).get(self._rkey(gate_id, eff_pkg)) or {}
        dig = self._pack_digest(gate_id, eff_pkg, rubric, tcards)
        if rec.get("review_status") == "PASS" and rec.get("reviewed_pack_digest") == dig: return None
        rsha = self._rubric_sha16(rubric)
        pfps = self._eff_pfps(gspec, gstate, eff_pkg, rec, rubric_sha=rsha)
        crounds = dict(rec.get("card_rounds") or {})
        blames: List[str] = []
        for c in tcards:
            if self.enable_carried_pass and pfps.get(c.id) == self._card_fp(c): continue
            if max(int(c.meta.get("review_round") or 0), int(crounds.get(c.id) or 0)) == self.max_rounds - 1:
                blames.append(c.id)
        if not blames: return None
        return {
            "code": "REVIEW_LAST_ROUND",
            "level": "warn",
            "gate_id": gate_id,
            "blame_ids": blames,
            "metric": {"current_round": self.max_rounds - 1, "max_rounds": self.max_rounds, "rounds_left": 1},
            "message": f"门禁 {gate_id} 中卡片 {', '.join(blames)} 已处于第 {self.max_rounds - 1}/{self.max_rounds} 轮盲审，若再次退回将触发熔断升级",
            "action": f"请严格逐条对照 {rubric} 修订 {', '.join(blames)} 后再提交盲审，或提请人类执行 mandate / human-signoff",
        }

    def _scan_staging_zones(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for zk, zv in self.store.staging_zones.items():
            if zv.get("path_glob") or zv.get("report_in_status") is False: continue
            zroot = self.store.scope_root / zk
            files: List[str] = []
            if zroot.is_dir() and not is_link_or_junction(zroot):
                files = [
                    p.relative_to(self.store.scope_root).as_posix()
                    for p in sorted(zroot.rglob("*"))
                    if p.is_file()
                    and not is_link_or_junction(p)
                    and not any(pt.startswith(".") for pt in p.relative_to(zroot).parts)
                ]
            out.append(
                {
                    "zone": zk,
                    "uri": f"vol://{self.cfg['domain_id']}/{self.store.scope_id}/{zk}",
                    "subdirs": [str(s) for s in (zv.get("subdirs") or [])],
                    "on_ingest": str(zv.get("on_ingest") or "keep"),
                    "files": files[:50],
                    "file_count": len(files),
                    "empty_hint": str(zv.get("empty_hint") or "").replace("{scope}", self.store.scope_id),
                    "nonempty_hint": str(zv.get("nonempty_hint") or "").replace("{scope}", self.store.scope_id),
                }
            )
        return out

    def compass_status(
        self,
        *,
        package_id: Optional[str] = None,
        gate_filter: Optional[str] = None,
        recent_devlogs: Optional[List[Dict[str, Any]]] = None,
        workspace_root: Optional[Path] = None,
        cards: Optional[Dict[str, CardRecord]] = None,
    ) -> Dict[str, Any]:
        cmap = cards if cards is not None else self.store.scan_cards()
        graph = self._graph(cmap)
        mandate = self.load_mandate()
        wbs = self._scan_wbs(workspace_root)
        st_zones = self._scan_staging_zones()
        st_total = sum(int(z["file_count"]) for z in st_zones)
        await_st = (not cmap) and bool(st_zones) and (st_total == 0)
        eff_st_pkg, pkg_c, closure_ids = (None, None, None)
        if package_id:
            try:
                eff_st_pkg, pkg_c, closure_ids = self._resolve_closure_target(cmap, graph, package_id)
            except KernelError:
                eff_st_pkg, pkg_c, closure_ids = (None, None, None)
        inst_stale = graph.all_stale_cards()
        sc_cards = {cid: cmap[cid] for cid in closure_ids if cid in cmap} if closure_ids is not None else None
        sc_graph = self._graph(sc_cards) if sc_cards is not None else None
        smap = graph.all_stale_cards(package_card=pkg_c) if pkg_c is not None else (sc_graph.all_stale_cards() if sc_graph is not None else inst_stale)
        memo: Dict[str, Any] = {"__gstate__": self.load_gates_state(), "__stale_inst__": inst_stale}

        g_sums: List[Dict[str, Any]] = []
        cur_g = self.gate_order[0] if self.gate_order else ""
        unp = False
        for gid in self.gate_order:
            if gate_filter and gid != gate_filter: continue
            gs = self.gates_by_id[gid]
            is_pg = str(gs.get("gate_scope") or "instance") == "package"
            try:
                chk_pkg = package_id if is_pg else (eff_st_pkg if (eff_st_pkg and pkg_c is None) else None)
                chk = self.check_gate_full(gid, cmap, graph, package_id=chk_pkg, run_hooks=False, _memo=memo)
                if not chk["passed"] and pkg_c is not None and not is_pg and sc_cards is not None and sc_graph is not None:
                    chk_c = self._check_closure_gate(gid, sc_cards, sc_graph, memo["__gstate__"], run_hooks=False, _visited={gid})
                    if chk_c["passed"]:
                        chk = chk_c
                gp = bool(chk["passed"])
                sw = bool(chk.get("soft_warned"))
                rsn = chk["reason"]
                ec = chk.get("error_code", "")
                wc = str(chk.get("warning_code") or "")
                rmd = str(chk.get("review_mode") or "")
            except (KernelError, ExprError) as exc:
                gp, sw, rsn, ec, wc, rmd = False, False, exc.message, exc.code, "", ""
            g_sums.append(
                {
                    "id": gid, "name": gs.get("name", gid), "gate_scope": gs.get("gate_scope", "instance"),
                    "enforcement": self._gate_enforcement(gid),
                    "status": "WARN_PASS" if sw else ("PASS" if gp else "PENDING"),
                    "soft_warned": sw, "review_mode": rmd, "error_code": ec,
                    **({"warning_code": wc} if wc else {}), "reason": rsn,
                }
            )
            if not gp and not unp:
                cur_g, unp = gid, True
        if not unp and self.gate_order:
            cur_g = self.gate_order[-1]
        cur_qpol, cur_idx = str((self.gates_by_id.get(cur_g) or {}).get("question_policy") or "H"), self.gate_index.get(cur_g, 0)
        h_qs, d_qs = [], []
        for c in sorted(cmap.values(), key=lambda x: x.id):
            if c.status in COLD_STATUSES or c.status == "archived" or (closure_ids is not None and c.id not in closure_ids):
                continue
            for idx, q in enumerate(c.meta.get("open_questions") or []):
                qs = str(q).strip()
                dm, pm = _DEFER_TAG_RE.match(qs), _PROV_TAG_RE.match(qs)
                entry = {"card_id": c.id, "index": str(idx), **({"due_gate": dm.group(1)} if dm else ({"kind": "provisional"} if pm else {})), "question": qs}
                prov_ok = bool(pm and pm.group(2).strip() and not _PROV_HARD_RISK_RE.search(pm.group(1) or ""))
                (d_qs if (cur_qpol != "H" and ((dm and self.gate_index.get(dm.group(1), -1) > cur_idx) or prov_ok)) else h_qs).append(entry)

        alias = self.cfg["cli_alias"]
        sf = f" --scope {self.store.scope_id}" if self.store.scope_id else ""
        orbit: List[str] = []
        for z in st_zones:
            if z["file_count"] > 0:
                nh = z["nonempty_hint"]
                if nh:
                    orbit.append(nh if nh.startswith(("./", "python3 ", "#")) else f"# {nh}")
                else:
                    orbit.append(f"# 暂存区 {z['zone']}/ 已有 {z['file_count']} 个待处理文件（见 data.staging_zones）")
        if not cmap:
            if await_st:
                for z in st_zones:
                    eh = z["empty_hint"]
                    if eh:
                        orbit.append(eh if eh.startswith(("./", "python3 ", "#")) else f"# {eh}")
            orbit.append(f"./gewu.command {alias} put{sf} --type {next(iter(self.store.objects.keys()), 'card')} --template")
        elif smap:
            orbit.extend([f"./gewu.command {alias} query{sf} --stale-only", f"./gewu.command {alias} put{sf} --id {next(iter(smap))} --touch-fresh"])
        elif h_qs:
            q_sha = f" --expected-sha {self.store.approval_sha_for_card(cmap[h_qs[0]['card_id']])}" if self.store.require_question_sha else ""
            orbit.append(
                f"./gewu.command {alias} put{sf} --id {h_qs[0]['card_id']}{q_sha} --resolve-question {h_qs[0]['index']} --answer \"<裁决结论>\" --by <决定者>"
            )
        elif unp:
            prjs = [c for c in sorted(cmap.values(), key=lambda x: x.id) if c.object_type == "project" and c.status not in COLD_STATUSES]
            hint_p = ""
            if not eff_st_pkg and prjs:
                p_by_v = {str(p.meta.get("project_id") or "").strip(): p.id for p in prjs if str(p.meta.get("project_id") or "").strip()}
                for dl in reversed(recent_devlogs or []):
                    for m_id in re.findall(r"\b[A-Z][A-Za-z0-9_]{0,11}-(?:[0-9]{4,}|[0-9a-f]{6,12})\b", str(dl.get("summary") or "")):
                        if m_id in cmap and (pv_d := str(cmap[m_id].meta.get("project_id") or "").strip()) in p_by_v:
                            hint_p = pv_d; break
                    if hint_p: break
            has_rub = bool(
                (self.gates_by_id.get(cur_g) or {}).get("rubric")
                or any(isinstance(cd, dict) and cd.get("rubric") for cd in ((self.gates_by_id.get(cur_g) or {}).get("conditional_checks") or []))
            )
            pf = f" --package {eff_st_pkg}" if eff_st_pkg else ""
            orbit.append(f"./gewu.command {alias} gate{sf}{pf} --id {cur_g} --mode check")
            if has_rub:
                orbit.append(f"./gewu.command {alias} gate{sf}{pf} --id {cur_g} --mode review-pack --focused")
            if hint_p and str((self.gates_by_id.get(cur_g) or {}).get("gate_scope") or "instance") != "package":
                orbit.append(f"./gewu.command {alias} gate{sf} --package {hint_p} --id {cur_g} --mode check")
        else:
            prjs = [c for c in sorted(cmap.values(), key=lambda x: x.id) if c.object_type == "project" and c.status not in COLD_STATUSES]
            orbit.append(f"./gewu.command {alias} query{sf} --q \"\"")

        cnts: Dict[str, int] = {}
        for c in cmap.values():
            if c.status not in COLD_STATUSES:
                cnts[c.object_type] = cnts.get(c.object_type, 0) + 1

        pkg_extra: Dict[str, Any] = {}
        if eff_st_pkg and pkg_c is None and closure_ids is not None:
            c_cnts_p: Dict[str, int] = {}
            for cid in sorted(closure_ids):
                mc_p = cmap.get(cid)
                if mc_p is not None and mc_p.status not in COLD_STATUSES:
                    c_cnts_p[mc_p.object_type] = c_cnts_p.get(mc_p.object_type, 0) + 1
            pkg_extra = {"package_id": eff_st_pkg, "closure_card_counts": c_cnts_p}
        elif pkg_c is not None and closure_ids is not None:
            c_cnts: Dict[str, int] = {}
            miss_sc: List[Dict[str, Any]] = []
            for cid in sorted(closure_ids):
                mc = cmap.get(cid)
                if mc is None or mc.status in COLD_STATUSES: continue
                c_cnts[mc.object_type] = c_cnts.get(mc.object_type, 0) + 1
                rec_sh = parse_sidecar_shas(mc.meta.get("sidecar_shas"))
                mc_sp = self.store.objects.get(mc.object_type) or {}
                for sname, scfg in sorted((mc_sp.get("attachments") or {}).items()):
                    if not isinstance(scfg, Mapping) or not scfg.get("required") or scfg.get("verify_on_gate") is False: continue
                    r_p, f_p = expand_attachment_path(
                        self.store.scope_root,
                        select_attachment_tmpl(scfg, mc.meta, self.store.dicts),
                        mc.id,
                        mc.meta,
                        card_rel=mc.rel_path,
                        partition_dir=str(mc_sp.get("dir") or ""),
                        status_bucket=self.store._status_bucket(mc_sp, mc.status),
                        strict=False,
                    )
                    akind = str(scfg.get("kind") or "file").strip()
                    ok_disk = (f_p is not None and f_p.is_file()) if akind == "file" else (f_p is not None and f_p.is_dir() and any(f_p.rglob("*")))
                    if str(sname) not in rec_sh or not ok_disk:
                        miss_sc.append({"card_id": mc.id, "object_type": mc.object_type, "slot": str(sname), "path": r_p})
            m_ids = list(
                dict.fromkeys(
                    [
                        *(self._resolve_ref_id(m, cmap, graph=graph) for mf in self._pkg_member_fields(pkg_c) for m in (pkg_c.meta.get(mf) or [])),
                        *(
                            c.id
                            for c in cmap.values()
                            if c.id != pkg_c.id and any(self._resolve_ref_id(u, cmap, graph=graph) == pkg_c.id for u in (c.meta.get("upstream_ids") or []))
                        ),
                    ]
                )
            )
            m_cards = [cmap[mid] for mid in m_ids if mid in cmap and cmap[mid].status not in _PKG_EXCL_STS]
            # "archived" is a settled/completed historical archive state (distinct from invalidated COLD_STATUSES), intentionally terminal.
            def _is_term_card(mc: CardRecord) -> bool:
                if mc.status in ("completed", "done", "closed", "released", "archived"): return True
                sp_m = self.store.objects.get(mc.object_type) or {}
                trs_m = sp_m.get("transitions")
                sts_m = sp_m.get("statuses") or []
                return bool(isinstance(trs_m, Mapping) and sts_m and mc.status != str(sts_m[0]) and not trs_m.get(mc.status))

            term_cnt = sum(1 for mc in m_cards if _is_term_card(mc))
            frz_cnt = sum(1 for mc in m_cards if mc.status == "frozen" or bool(mc.meta.get("frozen_by_package")))
            f_gates = [g for g in self.gates_list if g.get("freeze_on_signoff")]
            grecs = (memo.get("__gstate__") or {}).get("records") or {}
            has_frz = bool(pkg_c.meta.get("frozen_by_package")) or any(
                bool(
                    (
                        grecs.get(self._rkey(str(fg["id"]), pkg_c.id if str(fg.get("gate_scope") or "instance") == "package" else None))
                        or {}
                    ).get("human_signoff")
                )
                for fg in f_gates
            )
            frz_ok = bool(f_gates) and all(
                any(gs["id"] == str(fg["id"]) and gs["status"] == "PASS" for gs in g_sums)
                for fg in f_gates
                if not gate_filter or gate_filter == str(fg["id"])
            )
            frz_axis = "unfrozen" if not has_frz else ("current" if (frz_ok and not smap) else "stale")
            unscoped_ids = sorted(cid for cid, c in cmap.items() if c.status not in COLD_STATUSES and cid not in closure_ids)
            pkg_extra = {
                "package_id": pkg_c.id,
                "closure_card_counts": c_cnts,
                "missing_sidecars": miss_sc,
                "lifecycle_axes": {
                    "gates": "current" if (not unp and bool(g_sums)) else "pending",
                    "freeze": frz_axis,
                    "sidecars": "missing" if miss_sc else "complete",
                    "member_progress": {"total": len(m_cards), "terminal": term_cnt, "frozen": frz_cnt},
                },
                "unscoped_active_ids": unscoped_ids,
            }

        prj_sums: List[Dict[str, Any]] = []
        if "project" in self.store.objects and not package_id:
            pmap_s: Dict[str, Dict[str, Any]] = {
                str(c.meta.get("project_id") or c.id): {"id": c.id, "project_id": str(c.meta.get("project_id") or ""), "title": c.title, "research_mode": str(c.meta.get("research_mode") or ""), "total_cards": 0, "counts_by_type": {}, "open_questions": 0, "stale_count": 0}
                for c in sorted(cmap.values(), key=lambda x: x.id) if c.object_type == "project" and c.status not in COLD_STATUSES
            }
            for c in cmap.values():
                if c.status in COLD_STATUSES or c.status == "archived": continue
                pk = str(c.meta.get("project_id") or "").strip() or (PurePosixPath(c.rel_path).parts[1] if len(PurePosixPath(c.rel_path).parts) >= 2 and PurePosixPath(c.rel_path).parts[0] in ("50-projects", "60-projects") else "0000-default")
                ent = pmap_s.setdefault(pk, {"id": "", "project_id": pk, "title": pk, "research_mode": "", "total_cards": 0, "counts_by_type": {}, "open_questions": 0, "stale_count": 0})
                ent["total_cards"] += 1; ent["counts_by_type"][c.object_type] = ent["counts_by_type"].get(c.object_type, 0) + 1
                if c.id in smap: ent["stale_count"] += 1
                ent["open_questions"] += sum(1 for q in (c.meta.get("open_questions") or []) if not (_DEFER_TAG_RE.match(str(q).strip()) or _PROV_TAG_RE.match(str(q).strip())))
            prj_sums = [pmap_s[k] for k in sorted(pmap_s)]

        proj_hint_id = (
            str(pkg_c.meta.get("project_id") or "")
            if pkg_c is not None
            else (str(cmap[eff_st_pkg].meta.get("project_id") or eff_st_pkg) if (eff_st_pkg and eff_st_pkg in cmap) else str(eff_st_pkg or ""))
        )
        dec_extras: List[Dict[str, str]] = []
        dec_dir = self.store.scope_root / self.store.system_dir_name / "decisions"
        if dec_dir.is_dir() and not is_link_or_junction(dec_dir):
            for dp in sorted(dec_dir.glob("*.md"))[-10:]:
                if dp.is_file() and not is_link_or_junction(dp):
                    try:
                        dec_extras.append({"id": dp.stem, "title": dp.stem, "rel_path": dp.relative_to(self.store.scope_root).as_posix(), "body_sha256": sha256_16(dp.read_bytes())})
                    except OSError:
                        pass
        act_ct = graph.active_constraints(closure_ids=closure_ids, project_id=proj_hint_id, extra_constraints=dec_extras)
        return {
            "current_gate": cur_g, "all_gates_passed": not unp and bool(self.gate_order),
            **({"autonomy_level": self.autonomy_level} if self.autonomy_level else {}),
            "authority_mode": mandate.get("mode", "interactive"), "mandate": mandate,
            "card_counts": cnts, "total_active_cards": sum(cnts.values()),
            "staging_zones": st_zones, "staging_files_count": st_total, "awaiting_staging_input": await_st,
            **({"active_projects": [{"id": c.id, "project_id": str(c.meta.get("project_id") or ""), "title": c.title, "research_mode": str(c.meta.get("research_mode") or "")} for c in sorted(cmap.values(), key=lambda x: x.id) if c.object_type == "project" and c.status not in COLD_STATUSES]} if "project" in self.store.objects else {}),
            **({"projects_summary": prj_sums} if prj_sums else {}),
            **pkg_extra,
            "gates": g_sums, "stale_objects": smap,
            "open_questions_hard": h_qs, "open_questions_deferred": d_qs,
            "active_workbenches": wbs, "human_changes": self.store.scan_human_changes(cmap),
            "recent_devlog": (recent_devlogs or [])[-10:], "orbit_next": orbit,
            "active_constraints": act_ct,
            **({"retrieval_policy": "动工或定稿前须先经只读 query 实读 active_constraints 所指约束与裁决原卡，严禁凭摘要脑补覆盖"} if act_ct else {}),
        }

    def cascade_refresh(self, *, package_id: Optional[str] = None, actor: str = "Agent", trace: str = "") -> Dict[str, Any]:
        """In-process causal topological refresh of STALE cards, isolating frozen & broken-citation cards."""
        self.store.assert_writable()
        if not self.store.scope_root.is_dir():
            return {"package_id": None, "refreshed_ids": [], "skipped_frozen_ids": [], "skipped_broken_citations": {}, "remaining_stale_count": 0}
        cards = self.store.scan_cards()
        graph = self._graph(cards)
        eff_pkg, pkg_c, cids = self._resolve_closure_target(cards, graph, package_id) if package_id else (None, None, None)
        depth: Dict[str, int] = {}

        def _dep(u: str, vis: Set[str]) -> int:
            if u in depth: return depth[u]
            if u in vis or u not in cards: return 0
            ups = [up for up in (graph.upstream_edges.get(u) or ()) if up in cards and up != u]
            d_val = (1 + max(_dep(up, vis | {u}) for up in ups)) if ups else 0
            depth[u] = d_val
            return d_val

        for cid in sorted(cards):
            _dep(cid, set())
        refreshed: List[str] = []
        skipped_frz: List[str] = []
        skipped_brk: Dict[str, str] = {}
        for td in sorted(set(depth.values())):
            sc_g = self._graph({cid: cards[cid] for cid in cids if cid in cards}) if (cids is not None and pkg_c is None) else None
            smap = graph.all_stale_cards(package_card=pkg_c) if pkg_c is not None else (sc_g.all_stale_cards() if sc_g is not None else graph.all_stale_cards())
            tier_ids = [cid for cid in sorted(smap) if depth.get(cid, 0) == td and (cids is None or cid in cids)]
            if not tier_ids: continue
            todo: List[str] = []
            for cid in tier_ids:
                cr = cards.get(cid)
                if cr is None: continue
                if cr.status == "frozen" or bool(cr.meta.get("frozen_by_package")):
                    if cid not in skipped_frz: skipped_frz.append(cid)
                else:
                    todo.append(cid)
            if not todo: continue
            try:
                self.store.put_batch([{"id": i, "touch_fresh": True} for i in todo], actor=actor)
                refreshed.extend(todo)
            except (KernelError, ExprError):
                for i in todo:
                    try:
                        self.store.put_batch([{"id": i, "touch_fresh": True}], actor=actor)
                        refreshed.append(i)
                    except (KernelError, ExprError) as exc:
                        skipped_brk[i] = f"{getattr(exc, 'code', 'E_REFRESH_FAILED')}: {exc}"
            cards = self.store.scan_cards()
            graph = self._graph(cards)
        sc_g2 = self._graph({cid: cards[cid] for cid in cids if cid in cards}) if (cids is not None and pkg_c is None) else None
        rem_st = graph.all_stale_cards(package_card=pkg_c) if pkg_c is not None else (sc_g2.all_stale_cards() if sc_g2 is not None else graph.all_stale_cards())
        return {"package_id": eff_pkg, "refreshed_ids": refreshed, "skipped_frozen_ids": skipped_frz,
            "skipped_broken_citations": skipped_brk, "remaining_stale_count": len(rem_st)}
