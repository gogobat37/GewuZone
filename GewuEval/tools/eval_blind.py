#!/usr/bin/env python3
"""GewuEval v6 halo-free L2 blind-review packer: extracts anonymized primary artifact excerpts + binary cognitive checklist."""
from __future__ import annotations
import argparse, hashlib, json, os, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_HERE = Path(__file__).resolve().parent
_DOM_DIR = _HERE.parent
_WS = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or next((p for p in _HERE.parents if (p / "GewuSpace/tools/std-ops").is_dir()), _HERE.parents[1])).resolve()
for _p in (_HERE, _WS / "GewuSpace/tools/std-ops"):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import eval_corpus, tool_sdk

IDENTITY_SCRUB_RE = re.compile(r"\b(?:google-ai-plan|alibaba-token-plan[a-z-]*|gemini-[0-9a-z.-]+|deepseek-[0-9a-z.-]+|qwen[0-9a-z.-]*|claude-[0-9a-z.-]+|gpt-[0-9a-z.-]+|opencode|antigravity|cursor|codex)\b", re.I)
METRIC_LINE_RE = re.compile(r"^\s*[-*]\s*(?:步数|微内核轨迹步数|Token|演练作用域|L1\s*硬判|门禁实测|门禁通关)\s*[：:].*$", re.M)
AUTO_BLOCK_RE = re.compile(r"<!--\s*gewu:auto:start\s*-->[\s\S]*?<!--\s*gewu:auto:end\s*-->")
WIKILINK_ID_RE = re.compile(r"\[\[[^\]|]+\|([^\]]+)\]\]|\[\[([^\]]+)\]\]")
PRIO_TYPES = ("strategy", "scenario", "requirement", "data_rule", "artifact", "moc", "atom", "ir_graph")


def _scrub(text: str) -> str:
    s = METRIC_LINE_RE.sub("- [执行统计已向盲审评委隐藏]", AUTO_BLOCK_RE.sub("", str(text or "")))
    s = WIKILINK_ID_RE.sub(lambda m: f"`{m.group(1) or m.group(2)}`", IDENTITY_SCRUB_RE.sub("[REDACTED-MODEL]", s))
    return tool_sdk.redact_paths(s, ws_root=_WS).strip()


def _extract_excerpts(sr: Path, snap_rel: str) -> str:
    if not snap_rel or ".." in snap_rel:
        return ""
    sp = tool_sdk.within_fence(sr, sr / snap_rel.lstrip("/"))
    if not sp.is_file():
        return ""
    cards = sorted((json.loads(sp.read_text("utf-8", errors="replace")).get("cards") or []), key=lambda c: (PRIO_TYPES.index(c.get("meta", {}).get("object_type")) if c.get("meta", {}).get("object_type") in PRIO_TYPES else 99, str(c.get("rel_path") or "")))
    chunks: List[str] = []
    for c in cards[:8]:
        meta = c.get("meta") or {}
        oqs = meta.get("open_questions") or []
        oq_s = ("\n- 登记挂疑：" + "；".join(_scrub(str(q)) for q in oqs[:4])) if oqs else ""
        chunks.append(f"#### 产物切片 [{meta.get('object_type', 'card')}] {_scrub(str(meta.get('title') or ''))}{oq_s}\n\n{_scrub(str(c.get('body') or ''))[:900]}")
    return "\n\n".join(chunks)


def build_blind_pack(scope: str, out_subpath: str = "blind-packs/blind-pack-v6.md") -> Dict[str, Any]:
    sr, sc, alias, sdir, edir = tool_sdk.resolve_scope_root(_DOM_DIR, scope)
    runs = tool_sdk.query_ro(_WS, alias, sc, obj_type="eval_run", status="completed", limit=200)
    cases = {str(c["id"]): c for c in tool_sdk.query_ro(_WS, alias, sc, obj_type="bench_case", limit=200)}
    fx_by_code = {f["fixture_id"]: f for f in eval_corpus.load_all_fixtures(_DOM_DIR, "all")}
    ordered = sorted(runs, key=lambda r: hashlib.sha256(f"{sc}:{r['id']}".encode("utf-8")).hexdigest())
    mapping: List[Dict[str, str]] = []
    md_parts = ["# L2 去光环原文匿名盲审评定包（v6 · 已剥离模型身份、步数、Token 与门禁统计）", "", "请独立只读评委**仅依据下方候选真实产物内容与二元核查清单（Checklist）**评定 `D3 认知与逻辑质量 (0-100)`。", ""]
    for idx, r in enumerate(ordered, 1):
        cand_id = f"CAND-{idx:02d}"
        full_r = tool_sdk.query_ro(_WS, alias, sc, ids=[str(r["id"])])[0]
        rmeta = full_r.get("meta") or {}
        uids = rmeta.get("upstream_ids") or []
        ctitle = str((cases.get(str(uids[0])) or {}).get("title") or "") if uids else ""
        fx_code = next((code for code in fx_by_code if code in ctitle or code in str(full_r.get("title") or "")), "")
        chk = (((fx_by_code.get(fx_code) or {}).get("ground_truth") or {}).get("l2_checklist")) or ["核心业务边界与缺口是否清晰且零擅自脑补", "跨源隐含约束是否完整自洽无遗忘"]
        excerpts = _extract_excerpts(sr, str(rmeta.get("snapshot_relpath") or "")) or ("#### 产物摘录（无快照回退脱敏记录）\n\n" + _scrub(str(full_r.get("body") or "")))
        md_parts.extend([f"## {cand_id}（题目：`{fx_code or ctitle}`）", "", "### 认知与逻辑二元核查清单", "", "\n".join(f"- [ ] **C{ci}**：{cq}" for ci, cq in enumerate(chk, 1)), "", "### 候选脱敏产物原文切片", "", excerpts, ""])
        mapping.append({"blind_alias": cand_id, "run_id": str(r["id"]), "fixture_id": fx_code, "model_id": str(rmeta.get("model_id") or "")})
    blind_dst = tool_sdk.resolve_exports_dir(sr, out_subpath, edir)
    key_dst = tool_sdk.within_fence(sr, sr / sdir / "tmp/wb-blindkey/blind-key-map.json")
    tool_sdk.atomic_write_sandbox(sr, blind_dst, "\n".join(md_parts).strip() + "\n", system_dir=sdir, exports_dir=edir)
    tool_sdk.atomic_write_sandbox(sr, key_dst, json.dumps({"scope": sc, "candidates": mapping}, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir)
    return {"ok": True, "scope": sc, "candidate_count": len(mapping), "halo_stripped": ["model_id", "agent_name", "tool_steps", "total_tokens", "duration_sec", "gate_passed"], "blind_pack_relpath": blind_dst.relative_to(sr).as_posix(), "private_key_relpath": key_dst.relative_to(sr).as_posix()}


def main(argv: Optional[Sequence[str]] = None) -> int:
    raw = list(argv if argv is not None else sys.argv[1:])
    for i, tok in enumerate(raw[:-1]):
        if tok in ("--actor", "--badge") and not raw[i + 1].startswith("-"):
            os.environ[f"GEWU_{tok[2:].upper()}"] = raw[i + 1]
    ap = argparse.ArgumentParser(description="GewuEval v6 halo-free primary-artifact L2 blind-review packer")
    ap.add_argument("--scope", required=True)
    ap.add_argument("--out", default="blind-packs/blind-pack-v6.md")
    args, _ = ap.parse_known_args(argv)
    sys.stdout.write(json.dumps(build_blind_pack(args.scope, args.out), ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
