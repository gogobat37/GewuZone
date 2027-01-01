#!/usr/bin/env python3
"""Read-only Gate Hook verifying G13b completed REQ acceptance_receipt sidecars & DAT contract_schema anti-drift."""
from __future__ import annotations
import argparse, csv, hashlib, json, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

HEX16_RE, COLD_STATES = re.compile(r"^[0-9a-f]{16}$"), frozenset({"offline", "retired", "superseded", "declined"})
SKIP_PARTS = frozenset({"S10-system", "90-system", "release", "reviews", "tours", "_inactive", "G01-dropzone", "G03-slices", "G04-figures", "M01-decision", "M02-workbench", "10-origin", "20-assets", "30-slices", "40-figures"})
_sha16_obj = lambda obj: hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]
_sha16_bytes = lambda b: hashlib.sha256(b).hexdigest()[:16]


def _parse_fm(md_text: str) -> Dict[str, Any]:
    norm = md_text.replace("\r\n", "\n")
    if not norm.startswith("---\n") or "\n---\n" not in norm[4:]: return {}
    meta, cur_k = {}, None
    for ln in norm[4 : norm.find("\n---\n", 4)].splitlines():
        s = ln.strip()
        if not s or s.startswith("#"): continue
        if re.match(r"^\s*-\s+", ln) and cur_k: meta[cur_k].append(s[2:].strip().strip("\"'"))
        elif ":" in s:
            k, v = (x.strip() for x in s.split(":", 1))
            meta[k], cur_k = ([], k) if not v else (([x.strip().strip("\"'") for x in next(csv.reader([v[1:-1].strip()], skipinitialspace=True), []) if x.strip().strip("\"'")] if (v.startswith("[") and v.endswith("]") and v[1:-1].strip()) else ([] if v == "[]" else v.strip("\"'")), None))
    return meta


def _spec_reqs_dats_pts(cards: Dict[str, Dict[str, Any]], spec_id: str) -> Tuple[Set[str], Set[str], Set[str]]:
    sm = cards.get(spec_id) or {}
    mems = {str(x).split("#", 1)[0] for x in (sm.get("member_ids") or [])} | {cid for cid, cm in cards.items() if any(str(u).split("#", 1)[0] == spec_id for u in (cm.get("upstream_ids") or []))}
    reqs = {str(x).split("#", 1)[0] for x in (sm.get("requirement_ids") or []) if str(x).split("#", 1)[0] in cards} | {cid for cid in mems if cid in cards and cards[cid].get("object_type") == "requirement"}
    return reqs, {cid for cid in mems if cid in cards and cards[cid].get("object_type") == "data_rule"}, {cid for cid in mems if cid in cards and cards[cid].get("object_type") == "prototype"}


def _current_dat_rev(sroot: Path, cards: Dict[str, Dict[str, Any]], dat_id: str) -> str:
    dev_p, idx_p = sroot / f"S10-system/fixtures/{dat_id}/development.json", sroot / f"S10-system/fixtures/{dat_id}/index.json"
    if dev_p.is_file() and not dev_p.is_symlink(): return _sha16_bytes(dev_p.read_bytes())
    if idx_p.is_file() and not idx_p.is_symlink():
        try: return str(json.loads(idx_p.read_text("utf-8")).get("latest") or "")
        except (OSError, json.JSONDecodeError): return ""
    return str((cards.get(dat_id) or {}).get("fixture_revision") or "")


def _current_dat_schema_sha(sroot: Path, cards: Dict[str, Dict[str, Any]], dat_id: str) -> str:
    sp = sroot / f"S10-system/fixtures/{dat_id}/schema.json"
    return _sha16_bytes(sp.read_bytes()) if (sp.is_file() and not sp.is_symlink()) else str((cards.get(dat_id) or {}).get("contract_schema_sha256") or "").strip()


def _validate_receipt_obj(sroot: Path, cards: Dict[str, Dict[str, Any]], obj: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    sid = str(obj.get("spec_id") or "")
    if obj.get("verdict") != "pass" or obj.get("drift_detected") is not False or not sid or sid not in cards or cards[sid].get("object_type") != "spec": return None
    s_reqs, s_dats, s_pts = _spec_reqs_dats_pts(cards, sid)
    if not s_dats:
        if obj.get("mode") != "no_dat" or len(str(cards[sid].get("no_dat_reason") or "").strip()) < 4 or not str(obj.get("verify_note") or "").strip(): return None
        psh = obj.get("prototype_hashes") if isinstance(obj.get("prototype_hashes"), dict) else {}
        for pid in s_pts:
            ep = str(cards[pid].get("entry_html") or "").strip() or f"G12-prototype/{pid}/prototype.html"; hp = (sroot / ep).resolve()
            if ep.startswith("/") or (sroot / ep).is_symlink() or not hp.is_relative_to(sroot) or not hp.is_file() or str(psh.get(pid) or "") != _sha16_bytes(hp.read_bytes()): return None
        return {"spec_id": sid, "reqs": s_reqs}
    res, sch_map = obj.get("results"), (obj.get("contract_schema_shas") if isinstance(obj.get("contract_schema_shas"), dict) else {})
    if not isinstance(res, dict) or not res or not s_dats.issubset(set(res.keys())) or not all(isinstance(v, dict) and v.get("passed") is True and int(v.get("total") or 0) > 0 for v in res.values()): return None
    for did in s_dats:
        cur_rev, cur_sch = _current_dat_rev(sroot, cards, did), _current_dat_schema_sha(sroot, cards, did)
        if not cur_rev or str((res.get(did) or {}).get("revision") or "") != cur_rev: return None
        if cur_sch and str(sch_map.get(did) or (res.get(did) or {}).get("schema_sha16") or "") != cur_sch: return None
    return {"spec_id": sid, "reqs": s_reqs}


def verify_snapshot(snapshot_root: Path, package_id: str = "") -> Dict[str, Any]:
    sroot = snapshot_root.resolve()
    cards = {str(m["id"]): m for p in sorted(sroot.rglob("*.md")) if not p.is_symlink() and p.is_file() and not any(x in p.relative_to(sroot).parts for x in SKIP_PARTS) for m in [_parse_fm(p.read_text("utf-8-sig", errors="ignore"))] if m.get("id") and str(m.get("status") or "") not in COLD_STATES}
    target_reqs = _spec_reqs_dats_pts(cards, package_id)[0] if (package_id and package_id in cards) else {cid for cid, m in cards.items() if m.get("object_type") == "requirement"}
    receipt_reqs = sorted(
        cid
        for cid in target_reqs
        if cid in cards
        and (
            cards[cid].get("status") == "completed"
            or str(cards[cid].get("acceptance_sha256") or "").strip()
            or any(str(s).startswith("acceptance_receipt=") for s in (cards[cid].get("sidecar_shas") or []))
        )
    )
    if not receipt_reqs: return {"passed": True, "failures": [], "blame_ids": []}
    legacy_valid, fdir = {}, sroot / "S10-system/fixtures"
    for rp in (sorted(fdir.glob("acceptance-*.json")) if (fdir.is_dir() and not fdir.is_symlink()) else ()):
        if rp.is_file() and not rp.is_symlink():
            try: obj = json.loads(rp.read_text("utf-8"))
            except (OSError, json.JSONDecodeError): continue
            rsha = str(obj.get("receipt_sha16") or "")
            if HEX16_RE.fullmatch(rsha) and _sha16_obj({k: v for k, v in obj.items() if k != "receipt_sha16"}) == rsha and (vr := _validate_receipt_obj(sroot, cards, obj)): legacy_valid[rsha] = vr
    failures, blames = [], []
    for rid in receipt_reqs:
        asha, sc_p, rec = str(cards[rid].get("acceptance_sha256") or "").strip(), sroot / f"S10-system/state/acceptance/{rid}-receipt.json", None
        if HEX16_RE.fullmatch(asha) and sc_p.is_file() and not sc_p.is_symlink() and _sha16_bytes(sc_p.read_bytes()) == asha:
            try: rec = _validate_receipt_obj(sroot, cards, json.loads(sc_p.read_text("utf-8")))
            except (OSError, json.JSONDecodeError): rec = None
        rec = rec or (legacy_valid.get(asha) if HEX16_RE.fullmatch(asha) else None)
        if rec is None: failures.append(f"需求 {rid} 的 acceptance_sha256='{asha or 'missing'}' 未匹配有效、通过且未漂移的验收回执"); blames.append(rid)
        elif (package_id and rec["spec_id"] != package_id) or rid not in rec["reqs"]: failures.append(f"需求 {rid} 引用的验收回执属于 {rec['spec_id']}，与当前需求或 SPEC 不匹配"); blames.append(rid)
    return {"passed": not failures, "failures": failures, "blame_ids": blames}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only G13b acceptance receipt & DAT contract_schema anti-drift probe")
    ap.add_argument("--snapshot-root", required=True); ap.add_argument("--package", default="")
    args = ap.parse_args(argv); res = verify_snapshot(Path(args.snapshot_root), args.package)
    sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n"); return 0 if res["passed"] else 2


if __name__ == "__main__": raise SystemExit(main())
